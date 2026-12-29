"""Ask the one-shot trial what it is, or return to the signed selector."""

import struct
from dataclasses import asdict, dataclass, replace

from bench.input_lab.wire import CUES, FRAME, check

IDENTIFY = 0x82
FINISH = 0x83
METADATA = struct.Struct("<8s4I32sI4B")
COUNTERS = struct.Struct("<II2B")
EXITS = ("none", "refresh", "input_lost", "display_failed", "finish")


@dataclass(frozen=True)
class MapStats:
    reports: int
    frames: int
    max_batch: int
    exit: str


@dataclass(frozen=True)
class Receipt:
    sequence: int
    slot: int
    kind: int
    length: int
    sha256: str
    session: int
    cue: int
    returning: int
    on_map: int
    last_card: int
    map: MapStats | None = None

    @classmethod
    def parse(cls, data):
        check(len(data) == FRAME, "Malformed trial receipt")
        (
            magic,
            sequence,
            slot,
            kind,
            length,
            digest,
            session,
            cue,
            returning,
            on_map,
            card,
        ) = METADATA.unpack_from(data)
        check(
            magic in (b"POSLAB01", b"POSLAB02")
            and sequence
            and slot < 2
            and kind == 1
            and 512 <= length < 4 * 1024 * 1024
            and not length % 512,
            "Not a one-shot lab trial",
        )
        check(
            cue < len(CUES)
            and (cue <= 10 or (magic == b"POSLAB02" and not on_map))
            and returning < 2
            and on_map < 2
            and card <= 8,
            "Unknown trial state",
        )
        used = METADATA.size
        stats = None
        if magic == b"POSLAB02":
            reports, frames, peak, reason = COUNTERS.unpack_from(data, used)
            check(
                peak <= min(64, reports)
                and bool(reports) == bool(peak)
                and reason < len(EXITS)
                and not (on_map and reason)
                and (not on_map or frames)
                and (on_map or reason or not (reports or frames))
                and (not card or (reports >= 2 and frames >= 3)),
                "Invalid map counters",
            )
            stats = MapStats(reports, frames, peak, EXITS[reason])
            used += COUNTERS.size
        check(not any(data[used:]), "Unexpected trial receipt extension")
        return cls(
            sequence,
            slot,
            kind,
            length,
            digest.hex(),
            session,
            cue,
            returning,
            on_map,
            card,
            stats,
        )

    def public(self):
        return {
            k: v for k, v in asdict(self).items() if k != "session" and v is not None
        }


async def identify(monitor, expected=None):
    receipt = await monitor.exchange(IDENTIFY, b"", Receipt.parse)
    check(not receipt.returning, "Already returning")
    if expected is not None:
        check(
            all(receipt.public().get(k) == v for k, v in expected.items()),
            "Unexpected trial",
        )
    return receipt


async def finish(monitor, receipt):
    data = struct.pack(
        "<32sIB", bytes.fromhex(receipt.sha256), receipt.session, receipt.cue
    )
    ack = await monitor.exchange(FINISH, data, Receipt.parse)
    # Pointer activity can continue between the read and the return request.
    check(
        (ack.map is None) == (receipt.map is None)
        and ack == replace(receipt, returning=1, map=ack.map),
        "Return request unconfirmed",
    )
    return ack
