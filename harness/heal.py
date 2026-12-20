"""Small, explicit recovery policies built from the ordinary rig verbs.

Nothing here runs on the machine.  A recovery controller may use this module
after the gate surfaces a frozen context; the only mechanism remains
``peek``/``poke``/``run`` and every action remains in the transcript.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, replace
from typing import Callable

from .elf import PF_W, PF_X, ElfImage, Segment
from .protocol.codec import Snapshot
from .protocol.schema import MAX_PAYLOAD, Nak, Priv
from .transcript.record import digest, sha256
from .verbs.api import Event, Rig, VerbError


class HealRefused(Exception):
    """The observation does not justify this narrow recovery policy."""


@dataclass(frozen=True)
class RepairProgress:
    """Before each dispatch, what has been seen and what may happen next."""

    trap_sha256: str
    address: int
    expected_sha256: str
    observed_sha256: str
    # Only the damaged bytes, in original address order, relative to address.
    original: tuple[tuple[int, str], ...]
    phase: str = "write"
    confirmed: int = 0
    offered: int = 0

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, obj: dict) -> "RepairProgress":
        try:
            return cls(**(obj | {"original": tuple((i, s) for i, s in obj["original"])}))
        except (TypeError, KeyError, ValueError) as exc:
            raise HealRefused("invalid repair progress") from exc


class HealInterrupted(RuntimeError):
    """The machine may already have changed. Reconcile before continuing."""

    def __init__(self, progress: RepairProgress | None, error: Exception):
        self.progress = progress
        stage = "inspection" if progress is None else (
            f"{progress.phase}, {progress.confirmed} bytes confirmed, "
            f"{progress.offered} offered")
        super().__init__(f"repair interrupted during {stage} ({error})")


@dataclass(frozen=True)
class CodeRepair:
    """Machine-readable account of one executable-image repair."""

    hart: int
    cause: int
    epc: int
    priv: int
    segment: dict
    expected_sha256: str
    observed_sha256: str
    changed_bytes: int
    patches: tuple[dict, ...]
    diagnosis_ns: int
    repair_ns: int
    resume_ns: int
    total_ns: int

    def to_json(self) -> dict:
        return asdict(self)


def _different_runs(expected: bytes, observed: bytes) -> list[tuple[int, bytes]]:
    """Return maximal contiguous runs whose live bytes differ from the image."""

    if len(expected) != len(observed):
        raise ValueError("different-runs inputs must have equal lengths")
    runs: list[tuple[int, bytes]] = []
    start: int | None = None
    for offset, (want, have) in enumerate(zip(expected, observed, strict=True)):
        if want != have and start is None:
            start = offset
        elif want == have and start is not None:
            runs.append((start, expected[start:offset]))
            start = None
    if start is not None:
        runs.append((start, expected[start:]))
    return runs


def _executable_segment(image: ElfImage, epc: int) -> Segment:
    matches = [
        segment
        for segment in image.segments
        if segment.flags & PF_X and segment.paddr <= epc < segment.end
    ]
    if len(matches) != 1:
        raise HealRefused(
            f"trap pc 0x{epc:x} belongs to {len(matches)} executable segments"
        )
    segment = matches[0]
    if segment.flags & PF_W:
        raise HealRefused(
            f"executable segment at 0x{segment.paddr:x} is writable; "
            "a static corpus image is not authoritative for its live bytes"
        )
    return segment


def _frozen(rig: Rig, hart: int, snapshot: Snapshot) -> None:
    try:
        live = rig.regs(hart)
    except VerbError as exc:
        if exc.reason == Nak.HART_RUNNING:
            raise HealRefused(f"hart {hart} is running, no resume sent") from exc
        raise
    if live != snapshot:
        raise HealRefused(f"hart {hart} no longer has the original frozen context")


def _reconcile(state: RepairProgress, expected: bytes, live: bytes,
               limit: int) -> tuple[bytes, int]:
    """Only an ordered prefix of the offered changes can have landed."""
    original = bytearray(expected)
    end = total = 0
    for offset, raw in state.original:
        if (type(offset) is not int or offset < end or not isinstance(raw, str)
                or not raw or len(raw) > 2 * (limit - total)):
            raise HealRefused("invalid repair ranges or repair bound exceeded")
        try:
            old = bytes.fromhex(raw)
        except ValueError as exc:
            raise HealRefused("invalid saved executable bytes") from exc
        end = offset + len(old)
        if end > len(expected) or any(a == b for a, b in zip(old, expected[offset:end])):
            raise HealRefused("invalid repair range")
        original[offset:end] = old
        total += len(old)
    if (not total or sha256(bytes(original)) != state.observed_sha256
            or type(state.confirmed) is not int or type(state.offered) is not int
            or not 0 <= state.confirmed <= state.offered <= total
            or state.phase not in ("write", "verify", "run")
            or (state.phase != "write" and state.confirmed != total)):
        raise HealRefused("inconsistent or completed repair")
    applied = 0
    missing = False
    for before, want, have in zip(original, expected, live, strict=True):
        if have == before:
            missing |= before != want
        elif have == want and not missing:
            applied += 1
        else:
            raise HealRefused("executable changed outside the attempted repair")
    if not state.confirmed <= applied <= state.offered:
        raise HealRefused("executable disagrees with the recorded progress")
    return bytes(original), applied


def heal_executable_corruption(
    rig: Rig,
    event: Event,
    image: ElfImage,
    *,
    max_changed_bytes: int = 4096,
    pending: RepairProgress | None = None,
    checkpoint: Callable[[RepairProgress], None] | None = None,
) -> CodeRepair:
    """Repair a corrupted immutable RX segment and resume its frozen context.

    This deliberately recognizes only an illegal-instruction trap.  It does
    not guess that an arbitrary crash is code corruption: the trap PC must lie
    in one non-writable executable segment, the live segment must differ from
    the supplied image, and the difference must fit the caller's repair bound.
    The repaired bytes are read back before ``run`` resumes at the exact fault
    PC with the privilege captured by the gate.

    With exclusive control of the same boot, pass a previous interruption's
    progress to continue. A replacement operator may retrieve that progress
    from the last checkpoint. No diagnosis is inferred merely from finding
    clean bytes. Neither a running hart nor a different context is stopped.
    """

    started = time.perf_counter_ns()
    if event.name != "trap":
        raise HealRefused(f"expected a trap event, got {event.name!r}")
    fields = event.fields
    cause = fields.get("cause", -1)
    if type(cause) is not int or cause != 2:
        raise HealRefused(
            f"cause {cause} is not an illegal-instruction trap; no code repair inferred"
        )
    try:
        hart, epc = fields["hart"], fields["epc"]
        if type(hart) is not int or hart < 0 or type(epc) is not int:
            raise HealRefused("trap lacks a usable hart/epc")
        snapshot = fields["snapshot"]
        if not isinstance(snapshot, Snapshot) or snapshot.pc != epc:
            raise HealRefused("trap pc does not match a frozen snapshot")
        priv = Priv(int(snapshot.priv))
    except (KeyError, TypeError, ValueError) as exc:
        raise HealRefused("trap lacks a usable hart/epc/snapshot") from exc

    segment = _executable_segment(image, epc)
    expected = segment.image()
    identity = digest(event.to_json())
    if pending is not None and (
            pending.trap_sha256 != identity or pending.address != segment.paddr
            or pending.expected_sha256 != sha256(expected)):
        raise HealRefused("repair belongs to a different trap or image")
    try:
        _frozen(rig, hart, snapshot)
        live = rig.peek_chunked(segment.paddr, len(expected))
        if len(live) != len(expected):
            raise RuntimeError("incomplete executable read")
    except HealRefused:
        raise
    except Exception as exc:
        raise HealInterrupted(pending, exc) from exc

    if pending is None:
        observed, applied = live, 0
    else:
        observed, applied = _reconcile(pending, expected, live, max_changed_bytes)
    runs = _different_runs(expected, observed)
    diagnosis_done = time.perf_counter_ns()
    changed = sum(len(data) for _offset, data in runs)
    if changed == 0:
        raise HealRefused(
            "live executable matches the supplied image; corruption is not the diagnosis"
        )
    if changed > max_changed_bytes:
        raise HealRefused(
            f"{changed} changed executable bytes exceed repair bound "
            f"{max_changed_bytes}"
        )

    state = RepairProgress(
        identity, segment.paddr, sha256(expected), sha256(observed),
        tuple((off, observed[off:off + len(data)].hex()) for off, data in runs))

    def mark(phase: str, offered: int = 0) -> None:
        nonlocal state
        state = replace(state, phase=phase, confirmed=applied, offered=applied + offered)
        if checkpoint is not None:
            try:
                checkpoint(state)
            except Exception:
                # The callback runs before dispatch. A failed checkpoint
                # cannot justify attributing any new bytes to this operator.
                state = replace(state, offered=applied)
                raise

    try:
        for offset, data in _different_runs(expected, live):
            for pos in range(0, len(data), MAX_PAYLOAD):
                chunk = data[pos:pos + MAX_PAYLOAD]
                mark("write", len(chunk))
                rig.poke_chunked(segment.paddr + offset + pos, chunk)
                applied += len(chunk)
        mark("verify")
        if rig.peek_chunked(segment.paddr, len(expected)) != expected:
            raise RuntimeError("executable repair failed read-back verification")
        _frozen(rig, hart, snapshot)
        repair_done = time.perf_counter_ns()
        mark("run")
        rig.run(hart, epc, {}, priv)
        mark("complete")
    except Exception as exc:
        raise HealInterrupted(state, exc) from exc
    resumed = time.perf_counter_ns()
    return CodeRepair(
        hart=hart,
        cause=cause,
        epc=epc,
        priv=int(priv),
        segment=segment.summary(),
        expected_sha256=state.expected_sha256,
        observed_sha256=state.observed_sha256,
        changed_bytes=changed,
        patches=tuple({"addr": segment.paddr + offset, "len": len(data)}
                      for offset, data in runs),
        diagnosis_ns=diagnosis_done - started,
        repair_ns=repair_done - diagnosis_done,
        resume_ns=resumed - repair_done,
        total_ns=resumed - started,
    )
