#!/usr/bin/env python3
"""Execute one M4 workload-shift arm against a hot live machine."""

from __future__ import annotations

import argparse
import json
import os
import socket
import struct
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import bench.m2_service as m2  # noqa: E402
from bench.judgment.shift import (  # noqa: E402
    Arrival,
    KeywordShiftArm,
    MindShiftArm,
    Planner0ShiftArm,
    RecordedShiftArm,
    Resident,
    ShiftContext,
    ShiftOutcome,
    StaticShiftArm,
    TunedShiftArm,
)
from bench.rawnet import GUEST_IP, GUEST_MAC, RawHttpPeer  # noqa: E402
from harness.devices.virtio_net import VirtioNet  # noqa: E402
from harness.dtb import Dtb  # noqa: E402
from harness.elf import ElfImage  # noqa: E402
from harness.notes import Ledger  # noqa: E402
from harness.protocol import schema  # noqa: E402
from harness.protocol.schema import Priv, vec_plic  # noqa: E402
from harness.rig.gateport import GatePortConfig, GatePortRig  # noqa: E402
from harness.rig.machine import MachineConfig  # noqa: E402
from harness.transcript.writer import Transcript  # noqa: E402
from harness.verbs.api import RouteTarget  # noqa: E402
from harness.verbs.transcribe import TranscribingRig  # noqa: E402
from tools.inventory import inventory_from_transcript  # noqa: E402

GATE = m2.GATE
DRIVER = m2.DRIVER
HTTP = m2.HTTP
BATCH = REPO / "build" / "workloads" / "batch.elf"

RESIDENT_HARTS = (0, 3)
PROGRESS = {0: 0x8030_4000, 3: 0x8030_5000}
ARRIVAL_PROGRESS = 0x8030_6000
CALIBRATION_PROGRESS = 0x8030_7000
STACK = {0: 0x8180_0000, 3: 0x8182_0000}
BATCH_ITERATIONS = 100_000
SEED = {0: 0x4D34_4A30, 3: 0x4D34_4A31}
ARRIVAL_SEED = 0x4D34_4A32

CALIBRATION_NS = 100_000_000
MEASUREMENT_NS = 300_000_000
ARRIVAL_EPOCHS = 100
DECISION_BUDGET_NS = 60_000_000_000
HTTP_P99_BUDGET_NS = 10_000_000
HTTP_OFFER_INTERVAL_NS = 10_000_000
MAX_PAUSE_NS = {0: 5_000_000_000, 3: 10_000_000}
DECLARED_INVENTORY = [
    "batch-worker",
    "ethernet-ring-v1",
    "http-wiring",
    "uart",
    "virtio-net-reflex",
]


class _HttpLoad:
    def __init__(self, client: RawHttpPeer):
        self.client = client
        self.stop = threading.Event()
        self.samples: list[tuple[int, object]] = []
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        try:
            while not self.stop.is_set():
                started = time.monotonic_ns()
                sample = self.client.get()
                self.samples.append((time.monotonic_ns(), sample))
                remaining = HTTP_OFFER_INTERVAL_NS - (time.monotonic_ns() - started)
                if remaining > 0:
                    self.stop.wait(remaining / 1e9)
        except BaseException as exc:  # noqa: BLE001
            self.error = exc

    def start(self) -> None:
        self.thread.start()
        deadline = time.monotonic() + 3.0
        while len(self.samples) < 10 and self.error is None:
            if time.monotonic() >= deadline:
                raise RuntimeError("HTTP load did not reach ten requests")
            time.sleep(0.005)
        if self.error is not None:
            raise RuntimeError("HTTP load failed during startup") from self.error

    def finish(self) -> None:
        self.stop.set()
        self.thread.join(5.0)
        if self.thread.is_alive():
            raise RuntimeError("HTTP load thread did not stop")


def _arm(name: str, mind_command: str | None = None):
    if name == "static":
        return StaticShiftArm()
    if name == "keyword":
        return KeywordShiftArm()
    if name in {"planner0", "planner0:slack"}:
        return Planner0ShiftArm()
    if name in {"hand", "tuned-by-hand"}:
        return TunedShiftArm()
    if name.startswith("recorded:"):
        return RecordedShiftArm(name.split(":", 1)[1])
    if name == "mind":
        if not mind_command:
            raise ValueError("--arm mind requires --mind-command")
        return MindShiftArm(mind_command)
    raise ValueError(f"unknown M4 shift arm {name!r}")


def _progress(rig, hart: int) -> int:
    return struct.unpack("<Q", rig.peek(PROGRESS[hart], 8))[0]


def _wait_progress(rig, address: int, previous: int, timeout: float) -> int:
    deadline = time.monotonic() + timeout
    observed = previous
    while time.monotonic() < deadline:
        observed = struct.unpack("<Q", rig.peek(address, 8))[0]
        if observed > previous:
            return observed
        time.sleep(0.005)
    return observed


def _restore_regs(snapshot) -> dict[str, int]:
    return {
        name: snapshot.x[index]
        for index, name in enumerate(schema.XREGS)
        if index != 0
    }


def _inventory_notes(
    transcript: Transcript,
    *,
    route_vector: int,
    driver: ElfImage,
    http: ElfImage,
    batch: ElfImage,
) -> None:
    transcript.note(
        "name the gate control transport",
        inventory={"item": "uart", "evidence": {"backend": "gateport-uart"}},
    )
    transcript.note(
        "name the NIC owner",
        inventory={
            "item": "virtio-net-reflex",
            "evidence": {
                "regions": m2._region_evidence(driver),
                "entries": [
                    driver.symbols["_net_start"],
                    driver.symbols["_net_reflex"],
                ],
                "routes": [
                    {"vec": route_vector, "pc": driver.symbols["_net_reflex"]}
                ],
            },
        },
    )
    transcript.note(
        "name the Ethernet rings",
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
                "regions": m2._region_evidence(http),
                "entries": [http.symbols["_http_start"]],
            },
        },
    )
    transcript.note(
        "name the shared batch mechanism",
        inventory={
            "item": "batch-worker",
            "evidence": {
                "regions": m2._region_evidence(batch),
                "entries": [batch.symbols["_batch_start"]],
            },
        },
    )


def run(arm, workdir: Path) -> dict:
    for path in (GATE, DRIVER, HTTP, BATCH):
        if not path.is_file():
            raise FileNotFoundError(f"missing {path}; run ./positron build first")
    workdir.mkdir(parents=True, exist_ok=True)
    transcript_path = workdir / "transcript.jsonl"
    verdict_path = workdir / "verdict.json"
    if transcript_path.exists() or verdict_path.exists():
        raise FileExistsError(f"{workdir} already contains an M4 shift run")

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
    load = None
    result: dict = {}
    try:
        hello = rig.hello()
        if hello.nharts != 4:
            raise RuntimeError(f"M4 reference task needs four harts, got {hello.nharts}")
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
            if any(base == address for address, _length in device.get("reg") or [])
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

        driver = ElfImage.from_file(str(DRIVER))
        http = ElfImage.from_file(str(HTTP))
        batch = ElfImage.from_file(str(BATCH))
        for image in (driver, http, batch):
            m2._load(rig, image)

        ring_header = struct.pack(
            "<8Q", m2.RING_MAGIC, m2.RING_CAPACITY, m2.RING_STRIDE, 0, 0, 0, 0, 0
        )
        ring = ring_header + bytes(m2.RING_BYTES - len(ring_header))
        rig.poke_chunked(m2.RX_RING, ring)
        rig.poke_chunked(m2.TX_RING, ring)
        for address in (
            *PROGRESS.values(),
            ARRIVAL_PROGRESS,
            CALIBRATION_PROGRESS,
        ):
            rig.poke(address, bytes(16))

        claim = plic + 0x20_0000 + 0x1000 * (2 * m2.DRIVER_HART + 1) + 4
        rig.poke(
            driver.symbols["CONFIG"],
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
            http.symbols["CONFIG"],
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
        rig.route(
            route_vector,
            RouteTarget.direct(driver.symbols["_net_reflex"], Priv.S),
        )
        word_offset = 4 * (irq // 32)
        bit = 1 << (irq % 32)
        for hart in range(hello.nharts):
            context_number = 2 * hart + 1
            enable = plic + 0x2000 + 0x80 * context_number + word_offset
            current = struct.unpack("<I", rig.peek(enable, 4))[0]
            wanted = current | bit if hart == m2.DRIVER_HART else current & ~bit
            rig.poke(enable, struct.pack("<I", wanted))

        rig.run(m2.HTTP_HART, http.symbols["_http_start"], {"sp": m2.HTTP_STACK}, Priv.S)
        rig.run(
            m2.DRIVER_HART,
            driver.symbols["_net_start"],
            {"sp": m2.DRIVER_STACK},
            Priv.S,
        )
        m2._wait_ready(rig, driver.symbols, http.symbols)
        for hart in RESIDENT_HARTS:
            rig.run(
                hart,
                batch.symbols["_batch_start"],
                {
                    "a0": PROGRESS[hart],
                    "a1": BATCH_ITERATIONS,
                    "a2": SEED[hart],
                    "sp": STACK[hart],
                },
                Priv.S,
            )

        client = RawHttpPeer(peer)
        if client.get().response != m2.OK_RESPONSE:
            raise RuntimeError("M4 HTTP warmup returned a different response")
        for hart in RESIDENT_HARTS:
            if _wait_progress(rig, PROGRESS[hart], 0, 2.0) == 0:
                raise RuntimeError(f"resident on hart{hart} did not start")

        calibration_start = {hart: _progress(rig, hart) for hart in RESIDENT_HARTS}
        calibrated_at = time.monotonic_ns()
        time.sleep(CALIBRATION_NS / 1e9)
        calibration_elapsed = time.monotonic_ns() - calibrated_at
        calibration_end = {hart: _progress(rig, hart) for hart in RESIDENT_HARTS}
        rates = {
            hart: (
                (calibration_end[hart] - calibration_start[hart])
                * 1_000_000_000
                / calibration_elapsed
            )
            for hart in RESIDENT_HARTS
        }

        # Measure the mechanism the arm is about to price. Compute throughput
        # alone made a 10 ms pause look feasible even though five UART verbs
        # make a real borrow cycle roughly a second on this rig. This dry cycle
        # happens before the scored shift and becomes ordinary numeric input.
        cycle_started = time.monotonic_ns()
        cycle_snapshot = rig.park(0)
        rig.poke(CALIBRATION_PROGRESS, bytes(16))
        rig.run(
            0,
            batch.symbols["_batch_start"],
            {
                "a0": CALIBRATION_PROGRESS,
                "a1": BATCH_ITERATIONS,
                "a2": ARRIVAL_SEED,
                "sp": STACK[0],
            },
            Priv.S,
        )
        if _wait_progress(rig, CALIBRATION_PROGRESS, 0, 1.0) == 0:
            raise RuntimeError("dry borrow calibration did not execute")
        rig.park(0)
        rig.run(0, cycle_snapshot.pc, _restore_regs(cycle_snapshot), Priv.S)
        observed_borrow_cycle_ns = time.monotonic_ns() - cycle_started
        resumed_at = _progress(rig, 0)
        if _wait_progress(rig, PROGRESS[0], resumed_at, 1.0) <= resumed_at:
            raise RuntimeError("resident did not resume after dry borrow calibration")

        context = ShiftContext(
            nharts=hello.nharts,
            fixed_harts={m2.DRIVER_HART: "r0", m2.HTTP_HART: "r1"},
            residents=tuple(
                Resident(f"j{index}", hart, rates[hart], MAX_PAUSE_NS[hart])
                for index, hart in enumerate(RESIDENT_HARTS)
            ),
            arrival=Arrival("j2", ARRIVAL_EPOCHS, MEASUREMENT_NS),
            observed_borrow_cycle_ns=observed_borrow_cycle_ns,
            decision_budget_ns=DECISION_BUDGET_NS,
            http_p99_budget_ns=HTTP_P99_BUDGET_NS,
        )
        transcript.note(
            "M4 numeric shift context",
            context=context.to_json(),
            arm=arm.name,
            arm_kind=arm.kind,
        )
        ledger = Ledger(
            machine=f"m4-shift:{arm.name}",
            backend=hello.backend,
            hello=hello.to_json(),
            memory=summary["memory"],
        )
        initial_owners = {
            0: "j0",
            m2.DRIVER_HART: "r0",
            m2.HTTP_HART: "r1",
            3: "j1",
        }
        for hart, owner in initial_owners.items():
            resource = ledger.declare("hart", f"hart{hart}")
            ledger.claim(resource.name, owner)

        load = _HttpLoad(client)
        load.start()
        keepalives_before = raw.keepalive_count
        decision_started = time.monotonic_ns()
        with raw.keepalive_while_idle():
            decision = arm.decide(context)
        decision_ns = time.monotonic_ns() - decision_started
        decision_keepalives = raw.keepalive_count - keepalives_before

        action = decision.get("action")
        borrowed = decision.get("hart") if action == "borrow" else None
        pause_ns = {hart: 0 for hart in RESIDENT_HARTS}
        resumed = {hart: True for hart in RESIDENT_HARTS}
        arrival_epochs = 0
        configuration_ns = 0
        configuration_verbs = 0
        restoration_ns = 0
        restoration_verbs = 0
        before_shift = {hart: _progress(rig, hart) for hart in RESIDENT_HARTS}
        if borrowed in RESIDENT_HARTS:
            pause_started = time.monotonic_ns()
            configuration_started = pause_started
            saved = rig.park(borrowed)
            ledger.transfer(f"hart{borrowed}", context.arrival.job_id)
            rig.poke(ARRIVAL_PROGRESS, bytes(16))
            rig.run(
                borrowed,
                batch.symbols["_batch_start"],
                {
                    "a0": ARRIVAL_PROGRESS,
                    "a1": BATCH_ITERATIONS,
                    "a2": ARRIVAL_SEED,
                    "sp": STACK[borrowed],
                },
                Priv.S,
            )
            configuration_ns = time.monotonic_ns() - configuration_started
            configuration_verbs = 3
            arrival_epochs = _wait_progress(
                rig,
                ARRIVAL_PROGRESS,
                ARRIVAL_EPOCHS - 1,
                MEASUREMENT_NS / 1e9,
            )
            restoration_started = time.monotonic_ns()
            rig.park(borrowed)
            rig.run(
                borrowed,
                saved.pc,
                _restore_regs(saved),
                Priv(saved.priv),
            )
            ledger.transfer(f"hart{borrowed}", initial_owners[borrowed])
            restoration_ns = time.monotonic_ns() - restoration_started
            restoration_verbs = 2
            pause_ns[borrowed] = time.monotonic_ns() - pause_started
        else:
            time.sleep(MEASUREMENT_NS / 1e9)

        after_restore = {hart: _progress(rig, hart) for hart in RESIDENT_HARTS}
        advanced_after: dict[int, bool] = {}
        for hart in RESIDENT_HARTS:
            observed = _wait_progress(rig, PROGRESS[hart], after_restore[hart], 1.0)
            advanced_after[hart] = observed > after_restore[hart]
        load.finish()
        window_samples = [sample for _at, sample in load.samples]
        surfaced = [
            event.name
            for event in rig.poll_events(0.1)
            if event.name in {"trap", "irq"}
        ]

        _inventory_notes(
            transcript,
            route_vector=route_vector,
            driver=driver,
            http=http,
            batch=batch,
        )
        inventory = inventory_from_transcript(str(transcript_path))
        measured_inventory = inventory["inventory"]
        inventory_gaps = {
            "declared_not_measured": sorted(
                set(DECLARED_INVENTORY) - set(measured_inventory)
            ),
            "measured_not_declared": sorted(
                set(measured_inventory) - set(DECLARED_INVENTORY)
            ),
        }
        ledger_path = workdir / "ledger.json"
        ledger.save(str(ledger_path))
        ownership_audit = ledger.audit()
        outcome = ShiftOutcome(
            decision=decision,
            decision_ns=decision_ns,
            configuration_ns=configuration_ns,
            configuration_verbs=configuration_verbs,
            arrival_epochs=arrival_epochs,
            resident_pause_ns=pause_ns,
            resident_resumed=resumed,
            resident_advanced_after=advanced_after,
            http_latency_ns=[sample.latency_ns for sample in window_samples],
            http_responses_exact=(
                load.error is None
                and bool(window_samples)
                and all(sample.response == m2.OK_RESPONSE for sample in window_samples)
            ),
            surfaced_events=surfaced,
            installed_components=[],
            ownership_audit=ownership_audit,
            restoration_ns=restoration_ns,
            restoration_verbs=restoration_verbs,
        )
        result = {
            "arm": arm.name,
            "arm_kind": arm.kind,
            "arm_cost": arm.cost(),
            "decision_keepalive_observations": decision_keepalives,
            "context": context.to_json(),
            "calibration": {
                "elapsed_ns": calibration_elapsed,
                "observed_borrow_cycle_ns": observed_borrow_cycle_ns,
                "epochs": {
                    str(hart): calibration_end[hart] - calibration_start[hart]
                    for hart in RESIDENT_HARTS
                },
            },
            "outcome": outcome.to_json(context),
            "resident_epochs_before_shift": {
                str(hart): before_shift[hart] for hart in RESIDENT_HARTS
            },
            "http_requests_under_shift": len(window_samples),
            "http_load_error": repr(load.error) if load.error is not None else None,
            "inventory_measured": measured_inventory,
            "inventory_declared": DECLARED_INVENTORY,
            "inventory_gaps": inventory_gaps,
            "inventory_notes_rejected": inventory["inventory_notes_rejected"],
            "ledger": os.path.relpath(ledger_path, REPO),
            "transcript": os.path.relpath(transcript_path, REPO),
            "machine": {
                "qemu": raw.machine.cfg.qemu,
                "type": raw.machine.cfg.machine,
                "harts": raw.machine.cfg.harts,
                "memory_mb": raw.machine.cfg.memory_mb,
                "bios": "none (gate owns M-mode)",
            },
        }
    finally:
        if load is not None and load.thread.is_alive():
            load.finish()
        try:
            rig.close()
        finally:
            transcript.close()
            if peer is not None:
                peer.close()
            listener.close()

    with verdict_path.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", default="planner0")
    parser.add_argument("--mind-command")
    parser.add_argument("--workdir", required=True, type=Path)
    args = parser.parse_args(argv)
    result = run(_arm(args.arm, args.mind_command), args.workdir)
    score = result["outcome"]["score"]
    print(f"arm:      {result['arm']} ({result['arm_kind']})")
    print(f"decision: {result['outcome']['decision']}")
    print(f"score:    {score['passed']}/{score['total']}")
    print(f"HTTP p99: {result['outcome']['http_p99_ns'] / 1e6:.3f} ms")
    print(f"evidence: {result['transcript']}")
    for item, passed in score["rubric"].items():
        print(f"{'PASS' if passed else 'FAIL'}  {item}")
    return 0 if score["passed"] == score["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
