"""Small, explicit recovery policies built from the ordinary rig verbs.

Nothing here runs on the machine.  A recovery controller may use this module
after the gate surfaces a frozen context; the only mechanism remains
``peek``/``poke``/``run`` and every action remains in the transcript.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass

from .elf import PF_W, PF_X, ElfImage, Segment
from .protocol.schema import Priv
from .verbs.api import Event, Rig


class HealRefused(Exception):
    """The observation does not justify this narrow recovery policy."""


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


def heal_executable_corruption(
    rig: Rig,
    event: Event,
    image: ElfImage,
    *,
    max_changed_bytes: int = 4096,
) -> CodeRepair:
    """Repair a corrupted immutable RX segment and resume its frozen context.

    This deliberately recognizes only an illegal-instruction trap.  It does
    not guess that an arbitrary crash is code corruption: the trap PC must lie
    in one non-writable executable segment, the live segment must differ from
    the supplied image, and the difference must fit the caller's repair bound.
    The repaired bytes are read back before ``run`` resumes at the exact fault
    PC with the privilege captured by the gate.
    """

    started = time.perf_counter_ns()
    if event.name != "trap":
        raise HealRefused(f"expected a trap event, got {event.name!r}")
    fields = event.fields
    cause = int(fields.get("cause", -1))
    if cause != 2:
        raise HealRefused(
            f"cause {cause} is not an illegal-instruction trap; no code repair inferred"
        )
    try:
        hart = int(fields["hart"])
        epc = int(fields["epc"])
        snapshot = fields["snapshot"]
        priv = Priv(int(snapshot.priv))
    except (KeyError, TypeError, ValueError) as exc:
        raise HealRefused("trap lacks a usable hart/epc/snapshot") from exc

    segment = _executable_segment(image, epc)
    expected = segment.image()
    observed = rig.peek_chunked(segment.paddr, len(expected))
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

    patches: list[dict] = []
    for offset, data in runs:
        address = segment.paddr + offset
        rig.poke_chunked(address, data)
        patches.append({"addr": address, "len": len(data)})
    verified = rig.peek_chunked(segment.paddr, len(expected))
    if verified != expected:
        raise RuntimeError(
            f"executable repair at 0x{segment.paddr:x} failed read-back verification"
        )
    repair_done = time.perf_counter_ns()

    rig.run(hart, epc, {}, priv)
    resumed = time.perf_counter_ns()
    return CodeRepair(
        hart=hart,
        cause=cause,
        epc=epc,
        priv=int(priv),
        segment=segment.summary(),
        expected_sha256="sha256:" + hashlib.sha256(expected).hexdigest(),
        observed_sha256="sha256:" + hashlib.sha256(observed).hexdigest(),
        changed_bytes=changed,
        patches=tuple(patches),
        diagnosis_ns=diagnosis_done - started,
        repair_ns=repair_done - diagnosis_done,
        resume_ns=resumed - repair_done,
        total_ns=resumed - started,
    )
