"""Small, allocation-bounded codec for the media-v1 host presentation."""

from __future__ import annotations

import struct
from dataclasses import dataclass

MAGIC = b"PXMED1\0\0"
HEADER = struct.Struct("<8sBBH IQQ")
FRAME = 1
AUDIO = 2


@dataclass(frozen=True)
class Packet:
    kind: int
    sequence: int
    timestamp: int
    payload: bytes


def encode(packet: Packet) -> bytes:
    if packet.kind not in (FRAME, AUDIO):
        raise ValueError("media-v1 kind must be frame or audio")
    if len(packet.payload) > 0xFFFFFFFF:
        raise ValueError("media-v1 payload is too large")
    return HEADER.pack(
        MAGIC,
        packet.kind,
        0,
        HEADER.size,
        len(packet.payload),
        packet.sequence,
        packet.timestamp,
    ) + packet.payload


class Decoder:
    """Incremental decoder; malformed input is rejected before allocation."""

    def __init__(self, maximum: int = 128 * 1024) -> None:
        self.maximum = maximum
        self.buffer = bytearray()

    def feed(self, data: bytes) -> list[Packet]:
        self.buffer.extend(data)
        packets: list[Packet] = []
        while len(self.buffer) >= HEADER.size:
            magic, kind, flags, header_len, length, sequence, timestamp = HEADER.unpack(
                self.buffer[: HEADER.size]
            )
            if magic != MAGIC or flags != 0 or header_len != HEADER.size:
                raise ValueError("malformed media-v1 header")
            if kind not in (FRAME, AUDIO) or length > self.maximum:
                raise ValueError("invalid media-v1 packet")
            total = HEADER.size + length
            if len(self.buffer) < total:
                break
            payload = bytes(self.buffer[HEADER.size : total])
            del self.buffer[:total]
            packets.append(Packet(kind, sequence, timestamp, payload))
        if len(self.buffer) > HEADER.size + self.maximum:
            raise ValueError("media-v1 decoder buffer exceeded")
        return packets
