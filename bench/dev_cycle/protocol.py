"""Ask the one-shot trial what it is, or return to the signed selector."""

import struct
from dataclasses import dataclass

from bench.input_lab.wire import CUES, FRAME, check

IDENTIFY = 0x82
FINISH = 0x83
METADATA = struct.Struct("<8s4I32sI4B")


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

    @classmethod
    def parse(cls, data):
        check(
            len(data) == FRAME and not any(data[METADATA.size :]),
            "Malformed trial receipt",
        )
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
            magic == b"POSLAB01"
            and sequence
            and slot < 2
            and kind == 1
            and 512 <= length < 4 * 1024 * 1024
            and not length % 512,
            "Not a one-shot lab trial",
        )
        check(
            cue < len(CUES) and returning < 2 and on_map < 2 and card <= 8,
            "Unknown trial state",
        )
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
        )

    def public(self):
        return {k: v for k, v in vars(self).items() if k != "session"}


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
    check(vars(ack) == (vars(receipt) | {"returning": 1}), "Return request unconfirmed")
    return ack
