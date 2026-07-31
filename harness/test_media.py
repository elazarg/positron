from __future__ import annotations

import unittest

from harness.media import AUDIO, FRAME, Decoder, Packet, encode


class MediaTests(unittest.TestCase):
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
        decoder.feed(b"not-media-v1" + b"\0" * 32)


def decoder_packet(packet: Packet) -> Packet:
    return Decoder().feed(encode(packet))[0]
