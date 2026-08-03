"""The media wire codec.

`tests/test_media_presentation.py` covers everything the host does *with* a
frame — palettes, sinks, the mapped ring. This file covers the seam before that:
the framing that carries frames and PCM off the machine.

The header size is asserted against the number protocols/media.md publishes,
because a codec whose published header length disagrees with its implementation
is one no second implementation can be written against.
"""

from __future__ import annotations

import unittest

from harness.media import AUDIO, FRAME, HEADER, Decoder, Packet, encode


class MediaTests(unittest.TestCase):
    def test_the_header_is_the_size_the_protocol_publishes(self) -> None:
        self.assertEqual(HEADER.size, 32)

    def test_media_round_trip_across_fragments(self) -> None:
        wire = encode(Packet(FRAME, 7, 99, bytes(range(32))))
        decoder = Decoder()
        self.assertEqual(decoder.feed(wire[:5]), [])
        self.assertEqual(decoder.feed(wire[5:19]), [])
        self.assertEqual(decoder.feed(wire[19:]), [Packet(FRAME, 7, 99, bytes(range(32)))])

    def test_audio_packet(self) -> None:
        packet = Packet(AUDIO, 3, 44_100, b"\0\x80" * 64)
        self.assertEqual(decoder_packet(packet), packet)

    def test_bad_header_is_rejected(self) -> None:
        decoder = Decoder()
        with self.assertRaises(ValueError):
            decoder.feed(b"not-media" + b"\0" * 32)


def decoder_packet(packet: Packet) -> Packet:
    return Decoder().feed(encode(packet))[0]
