"""Protocol fixtures and correspondence with the RV64 wire definitions.

Three kinds of assertion live here, and they answer three different questions:

* **Golden** — do the bytes still look exactly like the committed
  `tests/data/golden_frames.json`?  A change here is a wire-format change, and
  it must be a deliberate one made in both implementations at once.
* **Invariant** — are the properties a second implementer will build against
  actually true?  The header is 20 bytes; the CRC covers bytes 4..16 plus the
  body and nothing else; `MAX_BODY` is refused on encode and on decode.  These
  are the sentences someone will read in `schema.py` and trust without checking.
* **Robustness** — can the decoder be wedged?  The real transport is a raw
  16550 (DESIGN.md §4): bytes are lost, the mind attaches mid-stream, a hostile
  workload can write anything into the UART.  A decoder that can be parked in a
  state where it never produces another frame is a machine that cannot be taken
  back, which is the one thing the design does not permit.
"""

from __future__ import annotations

import json
import random
import re
import struct
import unittest
from pathlib import Path

from harness import become
from harness.protocol import codec, golden, schema
from harness.protocol.codec import (
    Frame,
    FrameDecoder,
    ProtocolError,
    Snapshot,
    crc32,
    decode_cmd,
    decode_event,
    decode_nak,
    decode_reply,
    decode_snapshot,
    encode_frame,
    encode_snapshot,
)
from harness.protocol.schema import (
    HEADER_LEN,
    MAGIC,
    MAX_BODY,
    PROTO_VERSION,
    Event,
    Kind,
    Nak,
    Verb,
)

#: 10k strings is enough for the pathological shapes (a magic with a huge blen,
#: a frame cut one byte short) to appear thousands of times each.  The seed is
#: fixed so a failure is reproducible from the failure message alone.
FUZZ_ITERATIONS = 10_000
FUZZ_SEED = 0x5058_5054  # "PXPT"

FRAMES = tuple(c.frame for c in golden.CASES)

#: (case, field) pairs whose Python encoder default happens to equal the golden
#: value, so dropping the field from the JSON is invisible.  Listed explicitly
#: rather than inferred, because each one is a place a second implementer could
#: wrongly conclude the field is optional *on the wire*: it is not — every
#: header and body field is always transmitted, this is only about the
#: convenience defaults in `codec.encode_event`.
ENCODER_DEFAULTED = {("evt_hello", "proto_ver"), ("evt_hello", "tick_us")}


def feed_chunked(dec: FrameDecoder, data: bytes, rnd: random.Random,
                 lo: int = 1, hi: int = 64) -> list[Frame]:
    """Feed `data` in randomly sized pieces — the wire does not respect frames."""
    out: list[Frame] = []
    off = 0
    while off < len(data):
        n = rnd.randrange(lo, hi + 1)
        out += dec.feed(data[off : off + n])
        off += n
    return out


class TestFraming(unittest.TestCase):
    """The 20-byte header, and exactly what the CRC protects."""

    def test_header_is_exactly_twenty_bytes(self):
        self.assertEqual(HEADER_LEN, 20)
        self.assertEqual(codec._HDR.size, HEADER_LEN)
        empty = encode_frame(Kind.REPLY, Verb.POKE, 7)
        self.assertEqual(len(empty), HEADER_LEN)

    def test_header_field_offsets(self):
        frame = encode_frame(Kind.CMD, Verb.PEEK, 0x1234_5678, b"\xaa" * 5)
        self.assertEqual(frame[0:4], MAGIC)
        self.assertEqual(frame[4], PROTO_VERSION)
        self.assertEqual(frame[5], int(Kind.CMD))
        self.assertEqual(int.from_bytes(frame[6:8], "little"), int(Verb.PEEK))
        self.assertEqual(int.from_bytes(frame[8:12], "little"), 0x1234_5678)
        self.assertEqual(int.from_bytes(frame[12:16], "little"), 5)
        self.assertEqual(frame[20:], b"\xaa" * 5)
        self.assertEqual(len(frame), HEADER_LEN + 5)

    def test_crc_covers_bytes_4_to_16_plus_body(self):
        for case in golden.CASES:
            with self.subTest(case.name):
                stored = int.from_bytes(case.frame[16:20], "little")
                self.assertEqual(stored, crc32(case.frame[4:16] + case.frame[20:]))

    def test_crc_excludes_the_magic_and_itself(self):
        # If the magic were covered a resynchronising decoder could not verify a
        # frame it found by scanning; if the crc field were covered the value
        # would not exist.  Both are visible as inequalities.
        case = golden.by_name("cmd_poke")
        stored = int.from_bytes(case.frame[16:20], "little")
        self.assertNotEqual(stored, crc32(case.frame[0:16] + case.body))
        self.assertNotEqual(stored, crc32(case.frame[4:20] + case.body))

    def test_every_covered_byte_is_really_covered(self):
        # Flip one bit at every offset of a frame; nothing may decode.
        case = golden.by_name("cmd_run")
        for i in range(len(case.frame)):
            for bit in (0, 7):
                mutant = bytearray(case.frame)
                mutant[i] ^= 1 << bit
                dec = FrameDecoder()
                with self.subTest(offset=i, bit=bit):
                    self.assertEqual(dec.feed(bytes(mutant)), [])

    def test_body_bit_flip_is_caught(self):
        case = golden.by_name("reply_regs_cover")
        mutant = bytearray(case.frame)
        mutant[HEADER_LEN + 3] ^= 0x01
        dec = FrameDecoder()
        self.assertEqual(dec.feed(bytes(mutant)), [])
        self.assertEqual(dec.bad_crc, 1)

    def test_max_body_enforced_on_encode(self):
        biggest = encode_frame(Kind.CMD, Verb.POKE, 1, b"\x5a" * MAX_BODY)
        self.assertEqual(len(biggest), HEADER_LEN + MAX_BODY)
        self.assertEqual(FrameDecoder().feed(biggest)[0].body, b"\x5a" * MAX_BODY)
        with self.assertRaises(ProtocolError):
            encode_frame(Kind.CMD, Verb.POKE, 1, b"\x5a" * (MAX_BODY + 1))

    def test_max_body_enforced_on_decode(self):
        # A structurally perfect frame — right magic, right version, right CRC —
        # that claims a body the gate's static buffer could not hold.  It must be
        # refused, not merely truncated, and it must not eat the frame after it.
        body = b"\x00" * 8
        covered = struct.pack("<BBHII", PROTO_VERSION, int(Kind.CMD), int(Verb.POKE),
                              1, MAX_BODY + 1) + body
        oversized = MAGIC + covered[:12] + struct.pack("<I", crc32(covered)) + body
        good = golden.by_name("evt_irq").frame
        dec = FrameDecoder()
        frames = dec.feed(oversized + good)
        self.assertEqual([f.name for f in frames], ["irq"])
        self.assertGreater(dec.dropped, 0)

    def test_wrong_version_is_not_a_frame(self):
        case = golden.by_name("cmd_regs")
        mutant = bytearray(case.frame)
        mutant[4] = PROTO_VERSION + 1
        dec = FrameDecoder()
        self.assertEqual(dec.feed(bytes(mutant) + golden.by_name("evt_irq").frame),
                         [FrameDecoder().feed(golden.by_name("evt_irq").frame)[0]])

    def test_unknown_kind_is_not_a_frame(self):
        case = golden.by_name("cmd_regs")
        mutant = bytearray(case.frame)
        mutant[5] = 0x77
        self.assertEqual(FrameDecoder().feed(bytes(mutant)), [])

    def test_unknown_op_still_frames(self):
        # The framing layer is verb-agnostic on purpose: the gate must be able to
        # receive an unknown verb in order to NAK it (schema.Nak.UNKNOWN_VERB).
        frame = encode_frame(Kind.CMD, 0x7F, 3, b"\x01" * 4)
        (got,) = FrameDecoder().feed(frame)
        self.assertEqual(got.op, 0x7F)
        self.assertEqual(got.name, "verb:0x7f")
        self.assertEqual(schema.verb_name(0x7F), "verb:0x7f")
        self.assertEqual(schema.event_name(0xFF), "event:0xff")


class TestGoldenFrames(unittest.TestCase):
    """The committed JSON is the contract; these tests are its enforcement."""

    @classmethod
    def setUpClass(cls) -> None:
        with open(golden.GOLDEN_PATH, "r", encoding="utf-8") as f:
            cls.text = f.read()
        cls.entries = json.loads(cls.text)

    def test_committed_json_is_current(self):
        self.assertEqual(
            self.text, golden.to_json_text(),
            "tests/data/golden_frames.json is stale — regenerate with "
            "`python3 -m harness.protocol.golden --json > tests/data/golden_frames.json` "
            "and make sure you meant to change the wire format",
        )

    def test_every_case_is_exported(self):
        self.assertEqual([e["name"] for e in self.entries], [c.name for c in golden.CASES])
        self.assertEqual(len(set(c.name for c in golden.CASES)), len(golden.CASES))

    def test_exported_hex_matches_the_case(self):
        self.assertTrue(self.entries)
        for entry, case in zip(self.entries, golden.CASES, strict=True):
            with self.subTest(case.name):
                self.assertEqual(entry["hex"], case.frame.hex())
                self.assertEqual(entry["body_hex"], case.body.hex())
                self.assertEqual(entry["blen"], len(case.body))

    def test_exported_header_fields_agree_with_the_bytes(self):
        # A Rust reader trusts these integers; they must not be able to drift
        # from the hex sitting next to them.
        for entry in self.entries:
            with self.subTest(entry["name"]):
                frame = bytes.fromhex(entry["hex"])
                magic, ver, kind, op, tag, blen, crc = codec._HDR.unpack_from(frame, 0)
                self.assertEqual(magic, MAGIC)
                self.assertEqual(ver, PROTO_VERSION)
                self.assertEqual(kind, entry["kind_num"])
                self.assertEqual(Kind(kind).name.lower(), entry["kind"])
                self.assertEqual(op, entry["op"])
                self.assertEqual(tag, entry["tag"])
                self.assertEqual(blen, entry["blen"])
                self.assertEqual(crc, entry["crc32"])
                self.assertEqual(len(frame), HEADER_LEN + blen)
                self.assertEqual(frame[HEADER_LEN:].hex(), entry["body_hex"])

    def test_frames_rebuild_from_body_fields_alone(self):
        # The live exchange in test_gate_boot sends these bytes to the gate.
        for entry in self.entries:
            with self.subTest(entry["name"]):
                self.assertEqual(golden.build_frame(entry).hex(), entry["hex"])

    def test_every_exported_field_is_load_bearing(self):
        # Drop one field at a time: the frame must change or the rebuild must
        # fail.  A field nobody needs is a field the Rust side will get wrong
        # without anything noticing.  (Zero-valued fields are exempt: the
        # encoders default them to zero, so dropping one is invisible by
        # construction.)
        exercised = set()
        for entry in self.entries:
            for key, value in entry["body_fields"].items():
                if not value or (entry["name"], key) in ENCODER_DEFAULTED:
                    continue
                exercised.add(entry["kind"])
                thinner = dict(entry, body_fields={k: v for k, v in entry["body_fields"].items()
                                                   if k != key})
                with self.subTest(entry["name"], dropped=key):
                    try:
                        rebuilt = golden.build_frame(thinner).hex()
                    except (KeyError, TypeError, struct.error):
                        continue
                    self.assertNotEqual(rebuilt, entry["hex"])
        self.assertEqual(exercised, {kind.name.lower() for kind in Kind})

    def test_replies_correlate_with_a_command_by_tag(self):
        # The tag is the whole correlation mechanism; the golden set models a
        # real exchange so a reader can see which reply answers which command.
        commands = {(c.op, c.tag) for c in golden.cases_of(Kind.CMD)}
        for case in golden.cases_of(Kind.REPLY):
            with self.subTest(case.name):
                self.assertIn((case.op, case.tag), commands)

    def test_bad_crc_nak_cannot_correlate(self):
        # The RV64 decoder drops the bad frame. This host fixture covers the
        # reserved reason only, for which there is no trustworthy command tag.
        self.assertEqual(golden.by_name("nak_bad_crc").tag, 0)

    def test_events_carry_no_tag(self):
        for entry in self.entries:
            if entry["kind"] == "event":
                self.assertEqual(entry["tag"], 0, entry["name"])

    def test_body_fields_are_json_safe(self):
        # No Python-specific encodings: round-tripping through json must be a
        # no-op, or the Rust side is reading something we did not write.
        for entry in self.entries:
            with self.subTest(entry["name"]):
                self.assertEqual(json.loads(json.dumps(entry["body_fields"])),
                                 entry["body_fields"])

    def test_decoder_accepts_every_golden_frame(self):
        dec = FrameDecoder()
        frames = dec.feed(b"".join(FRAMES))
        self.assertEqual(len(frames), len(golden.CASES))
        self.assertEqual(dec.dropped, 0)
        self.assertEqual(dec.bad_crc, 0)
        for frame, case in zip(frames, golden.CASES):
            with self.subTest(case.name):
                self.assertEqual(frame.kind, case.kind)
                self.assertEqual(frame.op, case.op)
                self.assertEqual(frame.tag, case.tag)
                self.assertEqual(frame.body, case.body)

    def test_bodies_round_trip_through_the_decoders(self):
        for case in golden.CASES:
            with self.subTest(case.name):
                if case.kind is Kind.CMD:
                    self.assertEqual(decode_cmd(Verb(case.op), case.body), case.decoded)
                elif case.kind is Kind.REPLY:
                    self.assertEqual(decode_reply(Verb(case.op), case.body), case.decoded)
                elif case.kind is Kind.EVENT:
                    self.assertEqual(decode_event(Event(case.op), case.body), case.decoded)
                else:
                    self.assertEqual(decode_nak(case.body), case.decoded)

    def test_frame_names(self):
        for case in golden.CASES:
            (frame,) = FrameDecoder().feed(case.frame)
            expect = f"nak:{case.op_name}" if case.kind is Kind.NAK else case.op_name
            with self.subTest(case.name):
                self.assertEqual(frame.name, expect)

    def test_one_byte_at_a_time(self):
        # A 16550 delivers one byte per interrupt; the decoder may not care.
        for case in golden.CASES:
            dec = FrameDecoder()
            got: list[Frame] = []
            for i in range(len(case.frame)):
                got += dec.feed(case.frame[i : i + 1])
            with self.subTest(case.name):
                self.assertEqual(len(got), 1)
                self.assertEqual(got[0].body, case.body)
                self.assertEqual(dec.dropped, 0)


class TestSchemaCoverage(unittest.TestCase):
    """Adding a verb without adding a golden frame must break the build."""

    def test_gate_constants_match_the_python_wire_and_descriptor(self):
        source = Path(__file__).resolve().parents[1] / "gate" / "src"

        def check(file, values):
            rust = (source / (file + ".rs")).read_text(encoding="utf-8")
            literals = dict(re.findall(
                r"^(?:pub )?const (\w+): (?:u\d+|usize) = ([0-9a-fA-F_x]+);", rust, re.M))
            for name, value in values.items():
                with self.subTest(file=file, constant=name):
                    self.assertIn(name, literals)
                    self.assertEqual(int(literals[name], 0), value)
            return rust

        wire = check("wire", {
            "PROTO_VERSION": PROTO_VERSION, "HEADER_LEN": HEADER_LEN,
            "MAX_BODY": MAX_BODY, "SNAPSHOT_WORDS": schema.SNAPSHOT_WORDS,
            **{k.name: k for k in Kind}, **{"EV_" + e.name: e for e in Event},
        })
        self.assertIn(f'MAGIC: [u8; 4] = *b"{MAGIC.decode()}";', wire)
        expected = {
            **{v.name: v for v in Verb},
            **{"NAK_" + n.name: n for n in Nak if n not in (Nak.BAD_CRC, Nak.UNSUPPORTED)},
        }
        shared = check("shared", expected)
        self.assertEqual(set(re.findall(r"^pub const (\w+): u16 =", shared, re.M)), set(expected))
        check("clint", {k: getattr(schema, k) for k in (
            "TICK_MIN_US", "TICK_MAX_US", "TICK_DEFAULT_US")})
        check("harts", {"UNREACHABLE_TICKS": schema.UNREACHABLE_TICKS})
        check("route", {
            **{k: getattr(schema, k) for k in (
                "VEC_EXC_BASE", "VEC_PLIC_BASE", "IRQ_S_SOFT", "IRQ_M_SOFT",
                "IRQ_S_TIMER", "IRQ_M_TIMER", "IRQ_S_EXT")},
            **{"KIND_" + kind.name: kind for kind in schema.RouteKind},
        })
        check("transition", {k: getattr(become, k) for k in (
            "DESCRIPTOR_LEN", "DESCRIPTOR_VERSION", "CELL_MAX_SHIFT",
            "DEADLINE_MIN_US", "DEADLINE_MAX_US", "LOCAL_BECOME_MAGIC", "LOCAL_ACK_MAGIC")})

    def test_golden_activation_names_the_exact_staged_page(self):
        descriptor = golden.by_name("cmd_activate").decoded["descriptor"]
        self.assertEqual(len(descriptor), become.DESCRIPTOR_LEN)
        self.assertEqual(become.WorldDescriptor.decode(descriptor), golden.WORLD)

    def test_every_verb_has_a_command_case(self):
        covered = {c.op for c in golden.cases_of(Kind.CMD)}
        self.assertEqual(covered, {int(v) for v in Verb},
                         "a Verb has no golden command frame")

    def test_every_verb_has_a_reply_case(self):
        covered = {c.op for c in golden.cases_of(Kind.REPLY)}
        self.assertEqual(covered, {int(v) for v in Verb},
                         "a Verb has no golden reply frame")

    def test_every_event_has_a_case(self):
        covered = {c.op for c in golden.cases_of(Kind.EVENT)}
        self.assertEqual(covered, {int(e) for e in Event},
                         "an Event has no golden frame")

    def test_every_nak_reason_has_a_case(self):
        covered = {c.op for c in golden.cases_of(Kind.NAK)}
        self.assertEqual(covered, {int(n) for n in Nak},
                         "a Nak reason has no golden frame")

    def test_every_kind_has_a_case(self):
        self.assertEqual({c.kind for c in golden.CASES}, set(Kind))

    def test_bodies_cover_the_interesting_shapes(self):
        """Both ends of the range a verb can actually produce.

        The bound is `MAX_PAYLOAD`, not `MAX_BODY`: the gate NAKs a frame whose
        payload exceeds it, so no *reachable* frame carries a body of exactly
        `MAX_BODY`, and asserting one would be asserting an unreachable shape.

        `MAX_BODY` itself is still exercised, on the side where it matters: encoding
        a larger body is rejected (`test_max_body_is_enforced_on_encode`) and the
        decoder is fuzzed against oversized length fields.
        """
        blens = {len(c.body) for c in golden.CASES}
        self.assertIn(0, blens, "no zero-length body in the golden set")
        largest = schema.MAX_PAYLOAD + 12  # a poke: 12-byte prefix plus payload
        self.assertIn(largest, blens,
                      f"no maximal ({largest}-byte) body in the golden set")
        self.assertLessEqual(max(blens), MAX_BODY)

    def test_schema_tables_match_the_enums(self):
        self.assertEqual(set(schema.CMD_BODY), set(Verb))
        self.assertEqual(set(schema.REPLY_BODY), set(Verb))
        self.assertEqual(set(schema.EVENT_BODY), set(Event))


class TestSnapshots(unittest.TestCase):
    """The register file is the widest body on the wire; word order is the risk."""

    def test_length_is_fixed(self):
        self.assertEqual(schema.SNAPSHOT_WORDS, 32 + 2 + len(schema.SNAPSHOT_CSRS))
        self.assertEqual(schema.SNAPSHOT_LEN, schema.SNAPSHOT_WORDS * 8)
        self.assertEqual(len(encode_snapshot(Snapshot.zero())), schema.SNAPSHOT_LEN)

    def test_encode_decode_identity(self):
        for snap in (Snapshot.zero(), golden.SNAP_PARKED, golden.SNAP_TRAP, golden.SNAP_COVER):
            with self.subTest(snap.pc):
                self.assertEqual(decode_snapshot(encode_snapshot(snap)), snap)

    def test_word_order_is_x_then_pc_then_priv_then_csrs(self):
        raw = encode_snapshot(golden.SNAP_COVER)
        words = struct.unpack(f"<{schema.SNAPSHOT_WORDS}Q", raw)
        self.assertEqual(list(words[:32]), list(golden.SNAP_COVER.x))
        self.assertEqual(words[32], golden.SNAP_COVER.pc)
        self.assertEqual(words[33], golden.SNAP_COVER.priv)
        for i, name in enumerate(schema.SNAPSHOT_CSRS):
            self.assertEqual(words[34 + i], golden.SNAP_COVER.csrs[name], name)

    def test_decoding_at_an_offset(self):
        # `trap` carries a snapshot 32 bytes into its body; the offset form is
        # the one the mind actually uses.
        case = golden.by_name("evt_trap")
        self.assertEqual(decode_snapshot(case.body, 32), golden.SNAP_TRAP)

    def test_named_access(self):
        snap = golden.SNAP_TRAP
        self.assertEqual(snap.named("pc"), 0x8000_0034)
        self.assertEqual(snap.named("sp"), 0x8000_1000)
        self.assertEqual(snap.named("zero"), 0)
        self.assertEqual(snap.named("mcause"), 5)
        self.assertEqual(snap.named("priv"), int(schema.Priv.M))
        with self.assertRaises(KeyError):
            snap.named("mtvec")

    def test_json_round_trip(self):
        for snap in (golden.SNAP_PARKED, golden.SNAP_COVER):
            self.assertEqual(Snapshot.from_json(snap.to_json()), snap)

    def test_short_and_malformed_are_refused(self):
        with self.assertRaises(ProtocolError):
            decode_snapshot(b"\x00" * (schema.SNAPSHOT_LEN - 1))
        with self.assertRaises(ProtocolError):
            Snapshot(tuple([0] * 31), 0, 3, {})

    def test_max_u64_survives(self):
        top = 0xFFFF_FFFF_FFFF_FFFF
        snap = Snapshot((0,) + (top,) * 31, top, 3, {n: top for n in schema.SNAPSHOT_CSRS})
        self.assertEqual(decode_snapshot(encode_snapshot(snap)), snap)


class TestBodyCodecs(unittest.TestCase):
    """The per-verb bodies, at the edges the golden set cannot express."""

    def test_poke_length_mismatch_is_an_error(self):
        body = struct.pack("<QI", 0x8000_0000, 8) + b"\x01\x02"
        with self.assertRaises(ProtocolError):
            decode_cmd(Verb.POKE, body)

    def test_run_sets_round_trip(self):
        sets = [(schema.REG_PC, 0x8000_0000), (2, 0x8000_1000), (10, 0xFFFF_FFFF_FFFF_FFFF)]
        body = codec.encode_cmd(Verb.RUN, hart=2, priv=schema.Priv.S, sets=sets)
        self.assertEqual(len(body), 8 + 16 * len(sets))
        self.assertEqual(decode_cmd(Verb.RUN, body),
                         {"hart": 2, "priv": int(schema.Priv.S), "sets": sets})

    def test_sysreg_rw_flag(self):
        r = codec.encode_cmd(Verb.SYSREG, hart=2, csr=0x300, rw="r", value=0)
        w = codec.encode_cmd(Verb.SYSREG, hart=2, csr=0x300, rw="w", value=1)
        self.assertEqual(r[6], 0)
        self.assertEqual(w[6], 1)
        self.assertEqual(decode_cmd(Verb.SYSREG, w),
                         {"hart": 2, "csr": 0x300, "rw": "w", "value": 1})

    def test_tick_clamp_values_encode(self):
        for us in (schema.TICK_MIN_US, schema.TICK_DEFAULT_US, schema.TICK_MAX_US):
            body = codec.encode_cmd(Verb.TICK, period_us=us)
            self.assertEqual(decode_cmd(Verb.TICK, body)["period_us"], us)

    def test_max_payload_fits_one_frame(self):
        data = golden.pattern(schema.MAX_PAYLOAD)
        body = codec.encode_cmd(Verb.POKE, addr=0x8000_0000, data=data)
        self.assertLessEqual(len(body), MAX_BODY)
        frame = encode_frame(Kind.CMD, Verb.POKE, 1, body)
        (got,) = FrameDecoder().feed(frame)
        self.assertEqual(decode_cmd(Verb.POKE, got.body)["data"], data)

    def test_a_reply_of_the_wrong_shape_is_a_protocol_error(self):
        # Every fixed-size reply, one byte short and one byte long. The frame
        # had a good CRC, so the decoder is the first thing to see the fault,
        # and it must name it rather than leak `struct.error`.
        for verb, good in (
            (Verb.TICK, codec.encode_reply(Verb.TICK, 100_000)),
            (Verb.SYSREG, codec.encode_reply(Verb.SYSREG, 7)),
            (Verb.PREPARE, codec.encode_reply(Verb.PREPARE, (3, 4))),
        ):
            for body in (good[:-1], good + b"\0", b""):
                with self.subTest(verb=verb.name, length=len(body)):
                    with self.assertRaisesRegex(
                            codec.ProtocolError, verb.name.lower()):
                        codec.decode_reply(verb, body)
            # The control: the right shape still decodes.
            codec.decode_reply(verb, good)

    def test_events_naks_and_commands_of_the_wrong_shape_are_protocol_errors(self):
        with self.assertRaisesRegex(codec.ProtocolError, "hello event"):
            codec.decode_event(schema.Event.HELLO, b"\0" * 7)
        with self.assertRaisesRegex(codec.ProtocolError, "tick event"):
            codec.decode_event(schema.Event.TICK, b"\0" * 15)
        with self.assertRaisesRegex(codec.ProtocolError, "nak detail"):
            codec.decode_nak(b"\x01\x02\x03")
        self.assertEqual(codec.decode_nak(b""), 0, "an empty detail is zero, not a fault")
        with self.assertRaisesRegex(codec.ProtocolError, "peek command"):
            codec.decode_cmd(Verb.PEEK, b"\0" * 5)

    def test_unknown_verb_raises(self):
        with self.assertRaises(ValueError):
            decode_cmd(Verb(0x7F), b"")


class TestResynchronisation(unittest.TestCase):
    """Losing sync must cost bytes, never the stream."""

    def test_recovery_finds_a_complete_reply_behind_torn_and_bad_frames(self):
        torn = encode_frame(Kind.REPLY, Verb.PEEK, 7, bytes(4080))[:HEADER_LEN]
        valid = encode_frame(Kind.REPLY, Verb.PEEK, 8, b"result")
        bad = valid[:-1] + bytes([valid[-1] ^ 1])
        dec = FrameDecoder()
        prefix = torn + bad + torn
        self.assertEqual(dec.feed(prefix + valid[:-1]), [])
        self.assertEqual(dec.recover(), [])
        self.assertEqual(dec.buf, prefix + valid[:-1])
        self.assertEqual(dec.feed(valid[-1:]), [])
        self.assertEqual(dec.recover(), FrameDecoder().feed(valid))
        self.assertEqual((dec.torn, dec.dropped, dec.bad_crc), (1, len(prefix), 0))
        self.assertFalse(dec.buf)

    def test_a_fragmented_payload_may_itself_contain_complete_frames(self):
        nested = golden.by_name("evt_irq").frame + golden.by_name("evt_tick").frame
        frame = encode_frame(Kind.REPLY, Verb.PEEK, 9, nested + b"suffix")
        dec = FrameDecoder()
        self.assertEqual(dec.feed(frame[:-6]), [])
        self.assertEqual(dec.feed(frame[-6:]), FrameDecoder().feed(frame))
        self.assertEqual((dec.torn, dec.dropped, dec.bad_crc), (0, 0, 0))

    def test_garbage_frame_truncation_frame(self):
        garbage = bytes.fromhex("ff00deadbeef") * 3 + b"PXP"  # includes a near-magic
        first = golden.by_name("cmd_peek").frame
        cut = golden.by_name("cmd_poke").frame
        truncated = cut[: HEADER_LEN + 4]  # header claims 28 body bytes, 4 present
        second = golden.by_name("evt_irq").frame

        dec = FrameDecoder()
        frames = dec.feed(garbage + first + truncated + second)
        self.assertEqual([f.name for f in frames], ["peek", "irq"])
        self.assertEqual(frames[0].body, golden.by_name("cmd_peek").body)
        self.assertEqual(frames[1].body, golden.by_name("evt_irq").body)
        self.assertEqual(dec.dropped, len(garbage) + len(truncated))
        self.assertEqual(dec.bad_crc, 1)

    def test_a_partial_frame_waits_then_recovers(self):
        case = golden.by_name("reply_regs")
        missing = len(case.frame) - 100
        dec = FrameDecoder()
        self.assertEqual(dec.feed(case.frame[:100]), [])   # header + part of a snapshot
        self.assertEqual(dec.bad_crc, 0)                   # still waiting, not judging
        self.assertEqual(dec.feed(b"\x00" * missing), [])  # completed with the wrong bytes
        self.assertEqual(dec.bad_crc, 1)
        (frame,) = dec.feed(golden.by_name("evt_tick").frame)
        self.assertEqual(frame.name, "tick")

    def test_a_frame_split_across_arbitrary_chunks(self):
        rnd = random.Random(7)
        blob = b"".join(FRAMES)
        for _ in range(20):
            dec = FrameDecoder()
            got = feed_chunked(dec, blob, rnd, 1, 97)
            self.assertEqual(len(got), len(FRAMES))
            self.assertEqual(dec.dropped, 0)

    def test_duplicate_magic_prefix(self):
        # "PXPTPXPT..." — the hunt must not mistake the first for a header.
        case = golden.by_name("evt_irq")
        dec = FrameDecoder()
        (frame,) = dec.feed(MAGIC * 3 + case.frame)
        self.assertEqual(frame.body, case.body)
        self.assertEqual(dec.dropped, len(MAGIC) * 3)

    def test_magic_straddling_a_chunk_boundary(self):
        case = golden.by_name("cmd_regs")
        dec = FrameDecoder()
        self.assertEqual(dec.feed(b"\x01\x02" + case.frame[:2]), [])
        self.assertEqual(len(dec.feed(case.frame[2:])), 1)

    def test_buffer_never_grows_without_bound(self):
        # After any feed the decoder holds at most one incomplete frame.  This
        # is the memory-safety statement the gate's static buffer depends on.
        rnd = random.Random(11)
        dec = FrameDecoder()
        for _ in range(200):
            dec.feed(bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 300))))
            self.assertLess(len(dec.buf), HEADER_LEN + MAX_BODY)


class TestFuzz(unittest.TestCase):
    """The decoder cannot be wedged — not by loss, not by malice."""

    def _garbage(self, rnd: random.Random) -> bytes:
        flavour = rnd.randrange(6)
        if flavour == 0:  # pure noise
            return bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 97)))
        if flavour == 1:  # noise with a magic buried in it
            raw = bytearray(rnd.randrange(256) for _ in range(rnd.randrange(8, 97)))
            at = rnd.randrange(0, len(raw) - 3)
            raw[at : at + 4] = MAGIC
            return bytes(raw)
        if flavour == 2:  # a real frame cut short: a valid header, a missing body
            frame = rnd.choice(FRAMES)
            return frame[: rnd.randrange(1, min(len(frame), 128))]
        if flavour == 3:  # a real frame with one bit flipped
            raw = bytearray(rnd.choice(FRAMES)[:128])
            raw[rnd.randrange(len(raw))] ^= 1 << rnd.randrange(8)
            return bytes(raw)
        if flavour == 4:  # a plausible header with implausible fields
            return MAGIC + struct.pack(
                "<BBHII", rnd.randrange(256), rnd.randrange(256), rnd.randrange(1 << 16),
                rnd.randrange(1 << 32), rnd.randrange(1 << 32),
            ) + bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 17)))
        return MAGIC * rnd.randrange(1, 6)  # nothing but magic

    def test_decoder_survives_ten_thousand_hostile_strings(self):
        rnd = random.Random(FUZZ_SEED)
        marker = golden.by_name("evt_tick")
        #: Enough zeros to complete any pending body (blen <= MAX_BODY) so the
        #: decoder is forced to reach its verdict rather than keep waiting.
        flush = b"\x00" * (HEADER_LEN + MAX_BODY + 1)
        stream = FrameDecoder()  # one long-lived decoder, fed everything
        flushed = 0
        for i in range(FUZZ_ITERATIONS):
            junk = self._garbage(rnd)
            dec = FrameDecoder()
            try:
                got = feed_chunked(dec, junk + marker.frame, rnd)
                if not any(f.body == marker.body for f in got):
                    # The junk ended in a header claiming a body big enough to
                    # swallow the marker.  Completing it must expose the marker
                    # again — that is what resynchronisation means.
                    flushed += 1
                    got += dec.feed(flush)
                stream.feed(junk + marker.frame + flush)
            except Exception as exc:  # noqa: BLE001 - the point of the test
                self.fail(f"iteration {i} raised {exc!r} on {junk.hex()}")
            self.assertLess(len(dec.buf), HEADER_LEN + MAX_BODY, f"iteration {i}")
            self.assertLess(len(stream.buf), HEADER_LEN + MAX_BODY, f"iteration {i}")
            self.assertTrue(
                any(f.body == marker.body and f.op == marker.op for f in got),
                f"iteration {i}: marker frame lost after junk {junk.hex()}",
            )
        # Sanity: the corpus really did exercise the pathological path.
        self.assertGreater(flushed, 0, "no iteration ever left the decoder waiting")
        self.assertGreater(stream.bad_crc, 0, "the corpus never produced a bad CRC")

    def test_random_frames_round_trip(self):
        # Random *valid* frames, including empty and maximal bodies, in one blob.
        rnd = random.Random(FUZZ_SEED ^ 0xFFFF)
        made: list[bytes] = []
        blob = bytearray()
        for _ in range(200):
            kind = rnd.choice(list(Kind))
            op = rnd.randrange(1 << 16)
            tag = rnd.randrange(1 << 32)
            body = bytes(rnd.randrange(256) for _ in range(rnd.choice([0, 1, 7, 20, 333])))
            made.append(body)
            blob += encode_frame(kind, op, tag, body)
        dec = FrameDecoder()
        got = feed_chunked(dec, bytes(blob), rnd, 1, 200)
        self.assertEqual([f.body for f in got], made)
        self.assertEqual(dec.dropped, 0)


if __name__ == "__main__":  # pragma: no cover - CLI
    unittest.main()
