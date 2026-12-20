"""Tests for the RSP client.

Split deliberately in two.  The pure-protocol tests run everywhere and are the
regression net for the transforms that would corrupt data silently (RLE,
escaping, checksums, stop replies, register numbering).  The integration tests
boot a real QEMU, because "the protocol looks right" and "the machine did what
we asked" are different claims and only the second one matters at M0.

Set `POSITRON_NO_QEMU=1` to skip everything that needs an emulator.
"""

from __future__ import annotations

import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from harness.rig.rsp import (
    RspBusy,
    RspClient,
    RspError,
    RspTimeout,
    RspUnsupported,
    checksum,
    escape_binary,
    frame,
    hart_to_thread,
    normalise_thread,
    parse_stop_reply,
    parse_target_xml,
    rle_decode,
    thread_to_hart,
    unescape_binary,
)

NO_QEMU = os.environ.get("POSITRON_NO_QEMU")

# --------------------------------------------------------------------------
# A tiny RISC-V assembler, enough for the resume-scope experiment.  Written
# here rather than imported because the point of the experiment is that it
# depends on nothing but this file and QEMU.
# --------------------------------------------------------------------------

_T0, _T1 = 5, 6


def _auipc(rd: int, imm20: int) -> int:
    return ((imm20 & 0xFFFFF) << 12) | (rd << 7) | 0x17


def _addi(rd: int, rs1: int, imm: int) -> int:
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (rd << 7) | 0x13


def _ld(rd: int, rs1: int, imm: int) -> int:
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (3 << 12) | (rd << 7) | 0x03


def _sd(rs2: int, rs1: int, imm: int) -> int:
    imm &= 0xFFF
    return (((imm >> 5) & 0x7F) << 25) | (rs2 << 20) | (rs1 << 15) | (3 << 12) \
        | ((imm & 0x1F) << 7) | 0x23


def _jal(rd: int, off: int) -> int:
    off &= 0x1FFFFF
    return (((off >> 20) & 1) << 31) | (((off >> 1) & 0x3FF) << 21) \
        | (((off >> 11) & 1) << 20) | (((off >> 12) & 0xFF) << 12) \
        | (rd << 7) | 0x6F


def counting_loop(pc: int, counter: int) -> bytes:
    """`while (1) (*counter)++;` — pc-relative, so no `lui` sign-extension trap.

    `lui t0, 0x80002` on rv64 yields 0xFFFFFFFF80002000, not 0x80002000; the
    first version of this experiment measured nothing but that mistake.
    """
    delta = counter - pc
    hi = (delta + 0x800) >> 12
    lo = delta - (hi << 12)
    words = [
        _auipc(_T0, hi),
        _addi(_T0, _T0, lo),
        _ld(_T1, _T0, 0),
        _addi(_T1, _T1, 1),
        _sd(_T1, _T0, 0),
        _jal(0, -12),
    ]
    return b"".join(w.to_bytes(4, "little") for w in words)


# --------------------------------------------------------------------------
# Pure protocol
# --------------------------------------------------------------------------


class FramingTest(unittest.TestCase):
    def test_checksum_is_modulo_256_sum(self):
        self.assertEqual(checksum(b""), 0)
        self.assertEqual(checksum(b"qSupported"), sum(b"qSupported") & 0xFF)
        self.assertEqual(checksum(b"\xff" * 3), 0xFD)

    def test_frame_shape(self):
        self.assertEqual(frame(b"g"), b"$g#67")
        self.assertEqual(frame(b"vCont?"), b"$vCont?#" + b"%02x" % checksum(b"vCont?"))

    def test_frame_checksum_is_lowercase_two_digits(self):
        for payload in (b"", b"m0,1", b"\x01\x02"):
            f = frame(payload)
            self.assertEqual(len(f), len(payload) + 4)
            self.assertEqual(f[-2:], b"%02x" % checksum(payload))


class RleTest(unittest.TestCase):
    """`c*n` repeats the *previous* character `ord(n)-29` further times."""

    def test_no_star_is_identity(self):
        self.assertEqual(rle_decode(b"0123abcd"), b"0123abcd")

    def test_space_means_three_more(self):
        self.assertEqual(rle_decode(b"0* "), b"0000")

    def test_repeat_of_repeat(self):
        # 'a' + 3 more, then 'b' + 4 more.
        self.assertEqual(rle_decode(b"a* b*!"), b"aaaa" + b"bbbbb")

    def test_mid_payload(self):
        self.assertEqual(rle_decode(b"12x*$34"), b"12" + b"x" * 8 + b"34")

    def test_maximum_count(self):
        # '~' is 126 -> 97 further repeats, the largest gdb ever emits.
        self.assertEqual(rle_decode(b"z*~"), b"z" * 98)

    def test_a_g_reply_of_zeroes(self):
        encoded = b"0*z" + b"0" * 3   # 0 + 93 more, then three literal zeroes
        self.assertEqual(rle_decode(encoded), b"0" * 97)

    def test_rejects_leading_star(self):
        with self.assertRaises(RspError):
            rle_decode(b"*!")

    def test_rejects_truncated_escape(self):
        with self.assertRaises(RspError):
            rle_decode(b"a*")

    def test_rejects_impossible_count(self):
        with self.assertRaises(RspError):
            rle_decode(b"a*\x01")


class EscapeTest(unittest.TestCase):
    ROUND_TRIP = [b"", b"\x00" * 8, b"#$}*", bytes(range(256)),
                  b"}}}", b"}\x00}", b"*" * 40]

    def test_round_trip(self):
        for data in self.ROUND_TRIP:
            with self.subTest(data=data[:8]):
                self.assertEqual(unescape_binary(escape_binary(data)), data)

    def test_escapes_exactly_the_four_dangerous_bytes(self):
        self.assertEqual(escape_binary(b"#"), b"}\x03")
        self.assertEqual(escape_binary(b"$"), b"}\x04")
        self.assertEqual(escape_binary(b"}"), b"}]")
        self.assertEqual(escape_binary(b"*"), b"}\x0a")
        self.assertEqual(escape_binary(b"A"), b"A")

    def test_escaped_payload_never_contains_a_framing_byte(self):
        enc = escape_binary(bytes(range(256)))
        for bad in b"#$*":
            self.assertNotIn(bytes([bad]), enc)
        # '}' survives, but only ever as the escape prefix.
        self.assertEqual(unescape_binary(enc), bytes(range(256)))

    def test_unescape_rejects_dangling_escape(self):
        with self.assertRaises(RspError):
            unescape_binary(b"abc}")


class ThreadIdTest(unittest.TestCase):
    def test_qemu_zero_padding_is_normalised(self):
        self.assertEqual(normalise_thread("p01.01"), "p1.1")
        self.assertEqual(normalise_thread("p01.04"), "p1.4")
        self.assertEqual(normalise_thread("p1.2"), "p1.2")

    def test_hex_not_decimal(self):
        self.assertEqual(normalise_thread("p01.0a"), "p1.a")
        self.assertEqual(thread_to_hart("p1.a"), 9)

    def test_hart_round_trip(self):
        for hart in range(16):
            self.assertEqual(thread_to_hart(hart_to_thread(hart)), hart)

    def test_hart_numbering_is_one_based(self):
        self.assertEqual(hart_to_thread(0), "p1.1")
        self.assertEqual(thread_to_hart("p01.01"), 0)
        self.assertEqual(thread_to_hart("p01.04"), 3)

    def test_non_multiprocess_form(self):
        self.assertEqual(normalise_thread("02"), "2")


class StopReplyTest(unittest.TestCase):
    def test_interrupt_shape_observed_from_qemu(self):
        s = parse_stop_reply(b"T02thread:p01.01;")
        self.assertEqual(s.signal, 2)
        self.assertEqual(s.thread, "p1.1")
        self.assertEqual(s.hart, 0)
        self.assertIsNone(s.reason)
        self.assertEqual(s.values["thread"], "p01.01")

    def test_breakpoint_shape_observed_from_qemu(self):
        s = parse_stop_reply(b"T05thread:p01.03;")
        self.assertEqual(s.signal, 5)
        self.assertEqual(s.hart, 2)

    def test_swbreak_key_is_understood_if_a_stub_sends_it(self):
        s = parse_stop_reply(b"T05thread:p01.02;swbreak:;")
        self.assertEqual(s.reason, "swbreak")

    def test_watchpoint(self):
        s = parse_stop_reply(b"T05watch:80001000;thread:p01.01;")
        self.assertEqual(s.reason, "watch")
        self.assertEqual(s.values["watch"], "80001000")

    def test_register_values_are_kept_verbatim(self):
        s = parse_stop_reply(b"T0520:0010000000000000;thread:p01.01;")
        self.assertEqual(s.values["20"], "0010000000000000")

    def test_bare_s_packet(self):
        s = parse_stop_reply(b"S05")
        self.assertEqual((s.signal, s.thread, s.reason), (5, None, None))

    def test_exit(self):
        s = parse_stop_reply(b"W00")
        self.assertTrue(s.exited)
        self.assertEqual(s.exit_code, 0)
        self.assertEqual(s.reason, "exited")

    def test_terminated_by_signal(self):
        s = parse_stop_reply(b"X09")
        self.assertTrue(s.exited)
        self.assertEqual(s.signal, 9)

    def test_rejects_non_stop_reply(self):
        for bad in (b"", b"OK", b"E14"):
            with self.assertRaises(RspError):
                parse_stop_reply(bad)


class TargetXmlTest(unittest.TestCase):
    """QEMU's description is split over four `<xi:include>`d annexes with an
    undeclared `xi` prefix; both facts break a naive parser."""

    DOCS = {
        "target.xml": '<?xml version="1.0"?>'
                      '<!DOCTYPE target SYSTEM "gdb-target.dtd">'
                      "<target><architecture>riscv:rv64</architecture>"
                      '<xi:include href="cpu.xml"/>'
                      '<xi:include href="virtual.xml"/>'
                      '<xi:include href="csr.xml"/>'
                      "</target>",
        "cpu.xml": '<?xml version="1.0"?><feature name="org.gnu.gdb.riscv.cpu">'
                   '<reg name="zero" bitsize="64" type="int" regnum="0"/>'
                   '<reg name="ra" bitsize="64" type="code_ptr"/>'
                   '<reg name="pc" bitsize="64" type="code_ptr" regnum="32"/>'
                   "</feature>",
        "virtual.xml": '<?xml version="1.0"?><feature name="org.gnu.gdb.riscv.virtual">'
                       '<reg name="priv" bitsize="64" type="int" regnum="65"/></feature>',
        "csr.xml": '<?xml version="1.0"?><feature name="org.gnu.gdb.riscv.csr">'
                   '<reg name="mepc" bitsize="64" regnum="899"/>'
                   '<reg name="mcause" bitsize="64"/>'
                   '<reg name="mtval" bitsize="64"/></feature>',
    }

    def test_recursive_include_and_numbering(self):
        regs = parse_target_xml(self.DOCS)
        nums = {r.name: r.regnum for r in regs}
        self.assertEqual(nums["zero"], 0)
        self.assertEqual(nums["ra"], 1)      # implicit: continues the counter
        self.assertEqual(nums["pc"], 32)     # explicit regnum resets it
        self.assertEqual(nums["priv"], 65)
        self.assertEqual(nums["mepc"], 899)
        self.assertEqual(nums["mcause"], 900)  # continues from the explicit one
        self.assertEqual(nums["mtval"], 901)

    def test_bitsizes(self):
        regs = {r.name: r.bitsize for r in parse_target_xml(self.DOCS)}
        self.assertEqual(regs["pc"], 64)

    def test_namespace_declared_form_also_parses(self):
        docs = dict(self.DOCS)
        docs["target.xml"] = (
            '<target xmlns:xi="http://www.w3.org/2001/XInclude">'
            '<xi:include href="cpu.xml"/></target>')
        names = [r.name for r in parse_target_xml(docs)]
        self.assertEqual(names, ["zero", "ra", "pc"])

    def test_cyclic_include_terminates(self):
        docs = {"target.xml": '<target><xi:include href="target.xml"/>'
                              '<reg name="x" bitsize="64"/></target>'}
        self.assertEqual([r.name for r in parse_target_xml(docs)], ["x"])

    def test_missing_annex_is_survivable(self):
        docs = {"target.xml": '<target><xi:include href="gone.xml"/></target>'}
        self.assertEqual(parse_target_xml(docs), [])


# --------------------------------------------------------------------------
# Client behaviour against a scripted fake stub (no QEMU)
# --------------------------------------------------------------------------


class FakeStub(threading.Thread):
    """A minimal, deliberately awkward RSP server.

    It NAKs the first packet it ever receives and RLE-compresses one reply, so
    the retransmit and decode paths are exercised for real rather than in
    isolation.
    """

    daemon = True

    def __init__(self, replies: dict[bytes, bytes], nak_first: bool = False):
        super().__init__()
        self.replies = replies
        self.nak_first = nak_first
        self.received: list[bytes] = []
        self.listener = socket.socket()
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.conn: socket.socket | None = None

    def run(self) -> None:
        try:
            conn, _ = self.listener.accept()
        except OSError:
            return
        self.conn = conn
        buf = bytearray()
        naked = not self.nak_first
        while True:
            try:
                data = conn.recv(4096)
            except OSError:
                return
            if not data:
                return
            buf.extend(data)
            while True:
                start = buf.find(b"$")
                end = buf.find(b"#", start + 1) if start >= 0 else -1
                if start < 0 or end < 0 or len(buf) < end + 3:
                    break
                payload = bytes(buf[start + 1:end])
                del buf[:end + 3]
                if not naked:
                    naked = True
                    try:
                        conn.sendall(b"-")
                    except OSError:
                        return
                    continue
                try:
                    conn.sendall(b"+")
                except OSError:
                    return
                self.received.append(payload)
                reply = self.replies.get(payload, b"")
                try:
                    conn.sendall(frame(reply))
                except OSError:
                    return

    def stop(self) -> None:
        for s in (self.conn, self.listener):
            try:
                if s is not None:
                    s.close()
            except OSError:
                pass


_HANDSHAKE = {
    b"qSupported:multiprocess+;swbreak+;hwbreak+;qRelocInsn+;vContSupported+;xmlRegisters=riscv":
        b"PacketSize=1000;qXfer:features:read+;vContSupported+;multiprocess+",
    b"qXfer:features:read:target.xml:0,fe0":
        b"l<target><xi:include href=\"cpu.xml\"/></target>",
    b"qXfer:features:read:cpu.xml:0,fe0":
        b"l<feature name=\"cpu\"><reg name=\"zero\" bitsize=\"64\"/>"
        b"<reg name=\"pc\" bitsize=\"64\" regnum=\"32\"/></feature>",
    b"qfThreadInfo": b"mp01.01",
    b"qsThreadInfo": b"l",
    b"?": b"T05thread:p01.01;",
}


class FakeStubTest(unittest.TestCase):
    def _client(self, extra: dict[bytes, bytes] | None = None,
                nak_first: bool = False) -> tuple[RspClient, FakeStub]:
        replies = dict(_HANDSHAKE)
        replies.update(extra or {})
        stub = FakeStub(replies, nak_first=nak_first)
        stub.start()
        client = RspClient("127.0.0.1", stub.port, timeout=5.0)
        client.connect()
        self.addCleanup(stub.stop)
        self.addCleanup(client.close)
        return client, stub

    def test_handshake_parses_features_and_registers(self):
        c, _ = self._client()
        self.assertEqual(c.packet_size, 0x1000)
        self.assertTrue(c.supports("multiprocess"))
        self.assertTrue(c.supports("vContSupported"))
        self.assertEqual(c.threads, ["p1.1"])
        self.assertEqual(c.regnum("pc"), 32)
        self.assertTrue(c.has_reg("zero"))
        self.assertFalse(c.has_reg("mcause"))
        self.assertEqual(c.last_stop.signal, 5)

    def test_retransmit_after_nak(self):
        c, stub = self._client(nak_first=True)
        # The handshake completed at all, which means the NAKed first packet
        # was retransmitted rather than lost.
        self.assertEqual(c.packet_size, 0x1000)
        self.assertGreaterEqual(len(stub.received), 5)

    def test_rle_in_a_real_reply(self):
        # 32 zero bytes = 64 '0' characters = '0' plus 63 more: chr(63+29)='\\'.
        compressed = b"0*" + bytes([63 + 29])
        self.assertEqual(rle_decode(compressed), b"0" * 64)
        c, _ = self._client({b"m1000,20": compressed})
        self.assertEqual(c.read_mem(0x1000, 0x20), b"\x00" * 32)

    def test_error_reply_raises(self):
        c, _ = self._client({b"m0,8": b"E14", b"m1,1": b"aa"})
        with self.assertRaises(RspError) as ctx:
            c.read_mem(0, 8)
        self.assertNotIsInstance(ctx.exception, RspUnsupported)
        self.assertIn("14", str(ctx.exception))
        self.assertEqual(c.read_mem(1, 1), b"\xaa")

    def test_empty_reply_is_unsupported_not_error(self):
        c, _ = self._client()
        with self.assertRaises(RspUnsupported):
            c.cmd(b"qNeverHeardOfIt")

    def test_unsupported_is_a_kind_of_error(self):
        self.assertTrue(issubclass(RspUnsupported, RspError))

    def test_write_falls_back_to_M_when_X_is_unsupported(self):
        c, stub = self._client({b"M1000,4:deadbeef": b"OK"})
        c.write_mem(0x1000, bytes.fromhex("deadbeef"))
        self.assertIn(b"X0,0:", stub.received)     # probed once
        self.assertIn(b"M1000,4:deadbeef", stub.received)

    def test_binary_writes_used_when_available(self):
        payload = b"\x01#\x02$\x03}\x04*\x05"
        expect = b"X2000,%x:" % len(payload) + escape_binary(payload)
        c, stub = self._client({b"X0,0:": b"OK", expect: b"OK"})
        c.write_mem(0x2000, payload)
        self.assertIn(expect, stub.received)

    def test_reads_are_chunked_by_packet_size(self):
        # PacketSize 0x1000 -> at most 2044 bytes per m packet.
        replies = {}
        for off, n in ((0, 2044), (2044, 4)):
            replies[b"m%x,%x" % (0x80000000 + off, n)] = b"41" * n
        c, stub = self._client(replies)
        data = c.read_mem(0x80000000, 2048)
        self.assertEqual(data, b"A" * 2048)
        self.assertEqual([p for p in stub.received if p.startswith(b"m")],
                         [b"m80000000,7fc", b"m800007fc,4"])

    def test_qxfer_continuation(self):
        c, _ = self._client({
            b"qXfer:features:read:big.xml:0,fe0": b"m" + b"A" * 100,
            b"qXfer:features:read:big.xml:64,fe0": b"lBBB",
        })
        self.assertEqual(c.qxfer("features", "big.xml"), b"A" * 100 + b"BBB")

    def test_qxfer_unescapes(self):
        c, _ = self._client({
            b"qXfer:features:read:esc.xml:0,fe0": b"l" + escape_binary(b"a}b#c*d"),
        })
        self.assertEqual(c.qxfer("features", "esc.xml"), b"a}b#c*d")

    def test_multi_reply_thread_enumeration(self):
        stub = FakeStub(dict(_HANDSHAKE))
        # Rewire qsThreadInfo to answer a different id each time.
        seq = [b"mp01.02", b"mp01.03", b"mp01.04", b"l"]

        original = stub.replies.copy()

        class Rotating(dict):
            def get(self, key, default=b""):
                if key == b"qsThreadInfo":
                    return seq.pop(0) if seq else b"l"
                return original.get(key, default)

        stub.replies = Rotating()
        stub.start()
        self.addCleanup(stub.stop)
        c = RspClient("127.0.0.1", stub.port, timeout=5.0)
        self.addCleanup(c.close)
        c.connect()
        self.assertEqual(c.threads, ["p1.1", "p1.2", "p1.3", "p1.4"])

    def test_registers_split_by_the_feature_map(self):
        c, _ = self._client({b"g": b"01" + b"00" * 7 + b"02" + b"00" * 7})
        self.assertEqual(c.read_all(), [1, 2])

    def test_unavailable_and_partial_registers_never_become_zeros(self):
        for bad, reason in ((b"xx" * 8, "unavailable"), (b"XX" * 8, "unavailable"),
                            (b"1234", "truncated"), (b"abc", "invalid")):
            with self.subTest(bad=bad):
                c, _ = self._client({b"g": b"00" * 8 + bad})
                with self.assertRaisesRegex(RspError, reason):
                    c.read_all()

    def test_write_reg_uses_the_declared_bitsize(self):
        c, stub = self._client({b"P20=0000008000000000": b"OK"})
        c.write_reg(32, 0x80000000)
        self.assertIn(b"P20=0000008000000000", stub.received)

    def test_select_is_cached(self):
        c, stub = self._client({b"Hgp1.1": b"OK"})
        c.select("p1.1")
        c.select("p1.1")
        self.assertEqual(stub.received.count(b"Hgp1.1"), 1)

    def test_commands_are_refused_while_running(self):
        c, _ = self._client()
        c.cont()
        with self.assertRaises(RspBusy):
            c.read_mem(0x1000, 4)
        self.assertTrue(c.running)

    def test_wait_stop_returns_none_on_timeout(self):
        c, _ = self._client()
        c.cont()
        t0 = time.monotonic()
        self.assertIsNone(c.wait_stop(0.2))
        self.assertLess(time.monotonic() - t0, 2.0)

    def test_unknown_register_name(self):
        c, _ = self._client()
        with self.assertRaises(RspError):
            c.regnum("mcause")


class InterruptedExchange(unittest.TestCase):
    def _pair(self):
        c = RspClient("unused", 0, timeout=0.025)
        c.sock, peer = socket.socketpair()
        peer.settimeout(1.0)
        self.addCleanup(peer.close)
        self.addCleanup(c.close)
        return c, peer

    def test_incomplete_replies_end_the_untagged_stream(self):
        for request, start, call in (
            (b"m1000,1", b"+", lambda c: c.read_mem(0x1000, 1)),
            (b"m1000,1", b"+$aa#", lambda c: c.cmd_raw(b"m1000,1")),
            (b"vCont;c", b"", lambda c: c.cont()),
            (b"X0,0:", b"+", lambda c: c.write_mem(0x1000, b"A")),
        ):
            with self.subTest(request=request, start=start):
                c, peer = self._pair()
                peer.sendall(start)
                with self.assertRaises(RspTimeout):
                    call(c)
                self.assertIsNone(c.sock)
                with self.assertRaisesRegex(RspError, "not connected"):
                    c.read_mem(0x2000, 1)
                # No next command, fallback write, or implicit detach.
                self.assertEqual(peer.recv(4096), frame(request))
                self.assertEqual(peer.recv(4096), b"")

    def test_stop_poll_timeout_preserves_the_partial_packet(self):
        c, peer = self._pair()
        stop = frame(b"T05thread:p01.01;")
        peer.sendall(b"+" + stop[:5])
        c.cont()
        self.assertIsNone(c.wait_stop(c.timeout))
        self.assertIsNone(c.resync(c.timeout))
        with self.assertRaises(RspBusy):
            c.read_mem(0x2000, 1)
        peer.sendall(stop[5:])
        self.assertEqual(c.wait_stop(1.0).signal, 5)
        self.assertFalse(c.running)

    def test_lost_initial_stop_does_not_complete_a_handshake(self):
        c, peer = self._pair()
        sock, c.sock = c.sock, None
        peer.sendall(b"+" + frame(b"PacketSize=1000") + b"+" + frame(b"l") + b"+")
        with mock.patch.object(socket, "create_connection", return_value=sock):
            with self.assertRaises(RspTimeout):
                c.connect()
        self.assertIsNone(c.sock)
        self.assertEqual(sock.fileno(), -1)


# --------------------------------------------------------------------------
# The puppet over a stub that models a machine, not just a reply table
# --------------------------------------------------------------------------


class MachineStub(threading.Thread):
    """Enough of QEMU's gdbstub to run the puppet's verbs against.

    Two harts, thirty-three registers each, a byte-addressed memory, and the
    two behaviours the puppet's pause-and-resume discipline depends on: a bare
    0x03 stops everything and is answered with a stop reply naming a thread,
    and `vCont;c:<thread>` resumes exactly that thread without replying.
    """

    daemon = True
    PC = 32

    def __init__(self, harts: int = 2):
        super().__init__()
        self.nharts = harts
        self.regs = [dict.fromkeys(range(33), 0) for _ in range(harts)]
        self.mem: dict[int, int] = {}
        self.running: set[int] = set()
        self.selected = 0
        self.packets: list[bytes] = []
        #: What an interrupt's stop reply says. `None`: SIGINT on the hart that
        #: was resumed last, which is what QEMU reports.
        self.interrupt_reply: bytes | None = None
        #: Packets (by prefix) answered with an error instead of being obeyed.
        self.fail: dict[bytes, bytes] = {}
        #: Answer a packet with this prefix, then die.
        self.die_after: bytes | None = None
        self.last_resumed = 0
        self.listener = socket.socket()
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.port = self.listener.getsockname()[1]
        self.conn: socket.socket | None = None

    def stop(self) -> None:
        for s in (self.conn, self.listener):
            try:
                if s is not None:
                    s.close()
            except OSError:
                pass

    def hang_up(self) -> None:
        """The emulator dies: the connection closes under the client."""
        if self.conn is not None:
            self.conn.shutdown(socket.SHUT_RDWR)

    def run(self) -> None:
        try:
            conn, _ = self.listener.accept()
        except OSError:
            return
        self.conn = conn
        buf = bytearray()
        while True:
            try:
                data = conn.recv(4096)
            except OSError:
                return
            if not data:
                return
            buf.extend(data)
            try:
                self._drain(conn, buf)
            except OSError:
                return

    def _drain(self, conn: socket.socket, buf: bytearray) -> None:
        while buf:
            if buf[0] == 0x03:
                del buf[:1]
                if self.running:
                    reply = self.interrupt_reply or (
                        b"T02thread:p01.%02x;" % (self.last_resumed + 1))
                    self.running.clear()
                    conn.sendall(frame(reply))
                continue
            if buf[0] != ord("$"):
                del buf[:1]          # acks, and anything else between packets
                continue
            end = buf.find(b"#")
            if end < 0 or len(buf) < end + 3:
                return
            payload = bytes(buf[1:end])
            del buf[:end + 3]
            conn.sendall(b"+")
            self.packets.append(payload)
            reply = self._reply(payload)
            if reply is not None:
                conn.sendall(frame(reply))
            if self.die_after is not None and payload.startswith(self.die_after):
                conn.shutdown(socket.SHUT_RDWR)
                return

    def _reply(self, p: bytes) -> bytes | None:
        for prefix, error in self.fail.items():
            if p.startswith(prefix):
                return error
        if p.startswith(b"qSupported"):
            return b"PacketSize=1000;qXfer:features:read+;vContSupported+;multiprocess+"
        if p.startswith(b"qXfer:features:read:target.xml"):
            from harness.protocol.schema import XREGS
            regs = "".join(f'<reg name="{n}" bitsize="64"/>' for n in XREGS)
            return (f'l<target><feature name="cpu">{regs}'
                    '<reg name="pc" bitsize="64" regnum="32"/></feature></target>').encode()
        if p == b"qfThreadInfo":
            return b"m" + b",".join(b"p01.%02x" % (h + 1) for h in range(self.nharts))
        if p == b"qsThreadInfo":
            return b"l"
        if p == b"?":
            return b"T05thread:p01.01;"
        if p[:2] in (b"Hg", b"Hc"):
            self.selected = thread_to_hart(p[2:].decode())
            return b"OK"
        if p == b"g":
            return b"".join(self.regs[self.selected][n].to_bytes(8, "little").hex().encode()
                            for n in range(33))
        if p[:1] == b"p":
            return self.regs[self.selected][int(p[1:], 16)].to_bytes(8, "little").hex().encode()
        if p[:1] == b"P":
            num, _, value = p[1:].partition(b"=")
            self.regs[self.selected][int(num, 16)] = int.from_bytes(
                bytes.fromhex(value.decode()), "little")
            return b"OK"
        if p[:1] == b"m":
            addr, _, length = p[1:].partition(b",")
            base = int(addr, 16)
            return bytes(self.mem.get(base + i, 0)
                         for i in range(int(length, 16))).hex().encode()
        if p[:1] == b"M":
            head, _, data = p[1:].partition(b":")
            base = int(head.split(b",")[0], 16)
            for i, byte in enumerate(bytes.fromhex(data.decode())):
                self.mem[base + i] = byte
            return b"OK"
        if p.startswith(b"vCont;c"):
            self.last_resumed = thread_to_hart(p.split(b":")[1].decode())
            self.running.add(self.last_resumed)
            return None
        if p.startswith(b"vCont;s"):
            return b"T05thread:p01.%02x;" % (thread_to_hart(p.split(b":")[1].decode()) + 1)
        if p[:1] in (b"Z", b"z") or p == b"D":
            return b"OK"
        return b""


class PuppetOverAStubTest(unittest.TestCase):
    """The puppet's own discipline: pause, act, put back whoever was running."""

    RESERVED = 0x87FF_F000
    LOOP = 0x8000_1000

    def setUp(self):
        from types import SimpleNamespace

        from harness.rig.puppet import HartState, PuppetRig
        from harness.verbs.api import Hello

        self.HartState = HartState
        self.stub = MachineStub()
        self.stub.start()
        self.client = RspClient("127.0.0.1", self.stub.port, timeout=3.0)
        self.client.connect()
        self.addCleanup(self.stub.stop)
        self.addCleanup(self.client.close)
        machine = SimpleNamespace(
            rsp=self.client, stop=lambda: None, reset=lambda: None,
            serial_since=lambda mark: ("", mark))
        self.rig = PuppetRig(machine=machine)
        self.rig._nharts = 2
        self.rig._state = {0: HartState.PARKED, 1: HartState.PARKED}
        self.rig.reserved_addr = self.RESERVED
        self.rig.park_stub_addr = self.RESERVED
        self.rig.trap_catch_addr = self.RESERVED + 0x40
        self.rig.wake_stub_addr = self.RESERVED + 0x80
        self.rig._hello = Hello(
            proto_ver=1, gate_ver=0, nharts=2, boot_hart=0, gate_start=self.RESERVED,
            gate_len=0x1000, dtb_addr=0, dtb_len=0, tick_us=0, backend=self.rig.name)
        for hart in range(2):
            self.stub.regs[hart][MachineStub.PC] = self.RESERVED

    def _running(self, hart: int = 1) -> None:
        from harness.protocol.schema import Priv

        self.rig.run(hart, self.LOOP, {}, Priv.M)
        self._settle()
        self.assertEqual(self.stub.running, {hart})

    def _settle(self) -> None:
        """Let the stub thread catch up with packets that expect no reply."""
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            before = len(self.stub.packets)
            time.sleep(0.02)
            if len(self.stub.packets) == before:
                return

    def _assert_still_running(self, hart: int = 1) -> None:
        self._settle()
        self.assertEqual(self.rig._state[hart], self.HartState.RUNNING,
                         "a verb about something else parked a running hart")
        self.assertEqual(self.stub.regs[hart][MachineStub.PC], self.LOOP,
                         "its pc was rewritten to the park stub")
        self.assertEqual(self.stub.running, {hart}, "it was never resumed")
        self.assertEqual(self.rig.poll_events(0.0), [],
                         "the puppet's own interrupt was reported as an event")

    # -- the interrupt the puppet sent is not a stop the mind caused --------

    def test_a_peek_while_a_hart_runs_leaves_it_running(self):
        self._running()
        self.stub.mem[0x8000_0000] = 0xAB
        self.assertEqual(self.rig.peek(0x8000_0000, 2), b"\xab\x00")
        self._assert_still_running()

    def test_a_poke_while_a_hart_runs_leaves_it_running(self):
        self._running()
        self.rig.poke(0x8000_0100, b"\x01\x02")
        self.assertEqual(self.stub.mem[0x8000_0101], 2)
        self._assert_still_running()

    def test_regs_of_another_hart_leaves_the_running_one_running(self):
        self._running()
        self.assertEqual(self.rig.regs(0).pc, self.RESERVED)
        self._assert_still_running()

    def test_parking_an_already_parked_hart_leaves_the_running_one_running(self):
        self._running()
        self.assertEqual(self.rig.park(0).pc, self.RESERVED)
        self._assert_still_running()

    def test_parking_the_running_hart_parks_it_and_only_it(self):
        from harness.protocol.schema import Priv

        self._running(1)
        self.rig.run(0, self.LOOP + 0x100, {}, Priv.M)
        self._settle()
        snap = self.rig.park(1)
        self._settle()
        self.assertEqual(snap.pc, self.LOOP, "the snapshot is where it was running")
        self.assertEqual(self.rig._state, {0: self.HartState.RUNNING, 1: self.HartState.PARKED})
        self.assertEqual(self.stub.regs[1][MachineStub.PC], self.rig.park_stub_addr)
        self.assertEqual(self.stub.running, {0})
        self.assertEqual(self.rig.poll_events(0.0), [])

    def test_an_interrupt_reported_on_a_parked_hart_is_not_an_event(self):
        self._running()
        self.stub.interrupt_reply = b"T02thread:p01.01;"   # names hart 0, which is parked
        self.rig.peek(0x8000_0000, 1)
        self._assert_still_running()

    def test_a_trap_that_lands_during_a_pause_is_still_a_trap(self):
        # The control: a stop that is *not* the puppet's interrupt keeps its
        # meaning. The hart reached the trap catcher; it freezes, the mind is
        # told, and it is not resumed.
        self._running()
        self.stub.regs[1][MachineStub.PC] = self.rig.trap_catch_addr
        self.stub.interrupt_reply = b"T05thread:p01.02;"
        self.rig.peek(0x8000_0000, 1)
        self._settle()
        self.assertEqual(self.rig._state[1], self.HartState.FROZEN)
        self.assertEqual(self.stub.running, set())
        events = self.rig.poll_events(0.0)
        self.assertEqual([e.name for e in events], ["trap"])
        self.assertEqual(events[0].fields["hart"], 1)

    def test_a_breakpoint_elsewhere_still_parks_and_reports(self):
        # The other control: a stop the puppet did not ask for, somewhere that
        # is not the trap catcher, is still a stop the mind must hear about.
        self._running()
        self.stub.interrupt_reply = b"T05thread:p01.02;"
        self.rig.peek(0x8000_0000, 1)
        self._settle()
        self.assertEqual(self.rig._state[1], self.HartState.PARKED)
        self.assertEqual([e.name for e in self.rig.poll_events(0.0)], ["stop"])

    # -- failures say what they are and leave the books true ----------------

    def test_a_failed_run_puts_back_the_harts_it_paused(self):
        from harness.protocol.schema import Priv
        from harness.verbs.api import VerbError

        self._running(1)
        self.stub.fail[b"P"] = b"E14"            # every register write is refused
        with self.assertRaises(VerbError) as caught:
            self.rig.run(0, 0x8000_2000, {"a0": 7}, Priv.M)
        self.assertIn("run hart 0", str(caught.exception))
        self.assertEqual(self.rig._state[0], self.HartState.PARKED,
                         "a hart that never started is not running")
        self._settle()
        self.assertEqual(self.rig._state[1], self.HartState.RUNNING)
        self.assertEqual(self.stub.running, {1},
                         "the hart paused for the failed verb was left stopped "
                         "while the books said it was running")

    def test_a_hart_that_cannot_be_resumed_is_not_called_running(self):
        self._running(1)
        self.stub.die_after = b"m"
        # The peek itself is answered; what fails is putting hart 1 back,
        # because the emulator died in between.
        self.assertEqual(self.rig.peek(0x8000_0000, 1), b"\x00")
        self.assertNotEqual(self.rig._state[1], self.HartState.RUNNING)
        events = self.rig.poll_events(0.0)
        self.assertEqual([e.name for e in events], ["stop"])
        self.assertIn("not resumed", events[0].fields["reason"])

    def test_a_dead_emulator_is_a_closed_rig_for_every_verb(self):
        from harness.protocol.schema import Priv
        from harness.verbs.api import RigClosed

        verbs = {
            "regs": lambda: self.rig.regs(0),
            "run": lambda: self.rig.run(0, 0x8000_2000, {}, Priv.M),
            "park": lambda: self.rig.park(1),
            "sysreg": lambda: self.rig.sysreg("pc", "r", None, 0),
            "peek": lambda: self.rig.peek(0x8000_0000, 4),
        }
        self._running(1)
        self.stub.hang_up()
        for name, verb in verbs.items():
            with self.subTest(verb=name):
                with self.assertRaises(RigClosed):
                    verb()

    def test_a_refused_register_access_is_a_refusal_not_a_raw_transport_error(self):
        from harness.verbs.api import VerbError

        self.stub.fail[b"p"] = b"E14"
        with self.assertRaises(VerbError):
            self.rig.sysreg("pc", "r", None, 0)
        self.stub.fail = {b"g": b"E14"}
        with self.assertRaises(VerbError):
            self.rig.regs(0)
        with self.assertRaises(VerbError):
            self.rig.park(0)

    def test_short_core_does_not_supply_fictional_gprs(self):
        from harness.verbs.api import VerbError

        self.stub.fail = {b"g": b"00" * 8 * 31}
        with self.assertRaisesRegex(VerbError, "incomplete core"):
            self.rig.regs(0)
        self.stub.fail.clear()
        self.assertEqual(self.rig.regs(0).csrs, {})  # stub declares none

    def test_reset_forgets_events_from_the_previous_machine(self):
        from harness.verbs.api import Event

        self.rig._pending.append(Event("trap", {"hart": 1, "cause": 2}))
        self.rig._run_started[1] = time.monotonic()
        hello = self.rig._hello
        self.rig._boot = lambda: hello        # type: ignore[method-assign]
        self.rig.reset()
        self.assertEqual(self.rig._pending, [],
                         "a trap from before the power cycle was delivered after it")
        self.assertEqual(self.rig._run_started, {})


# --------------------------------------------------------------------------
# Integration: a real QEMU
# --------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class QemuFixture:
    """Bare QEMU + RspClient, without depending on `machine.py`.

    Kept independent on purpose: if `machine.py` regresses, these tests should
    still say whether the *protocol* is sound.
    """

    def __init__(self, harts: int = 4, extra: tuple[str, ...] = ()):
        self.tmp = tempfile.TemporaryDirectory(prefix="positron-rsp-")
        self.port = _free_port()
        argv = ["qemu-system-riscv64", "-M", "virt", "-cpu", "rv64",
                "-m", "128M", "-smp", str(harts), "-display", "none",
                "-serial", "file:" + os.path.join(self.tmp.name, "serial.log"),
                "-bios", "none", "-S", "-gdb", f"tcp::{self.port}", *extra]
        self.proc = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.client = RspClient("127.0.0.1", self.port, timeout=10.0)
        deadline = time.monotonic() + 20
        while True:
            try:
                self.client.connect()
                break
            except OSError:
                if time.monotonic() > deadline or self.proc.poll() is not None:
                    self.close()
                    raise RuntimeError("QEMU did not come up")
                time.sleep(0.02)

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:
            pass
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(3)
        self.tmp.cleanup()


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
class QemuHandshakeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fix = QemuFixture()
        cls.c = cls.fix.client

    @classmethod
    def tearDownClass(cls):
        cls.fix.close()

    def test_negotiated_features(self):
        # The exact PacketSize is QEMU's business and it has changed: 0x1000
        # through 10.1.0, 0x20020 by 10.2.1.  Pinning the number here only
        # dated the suite.  What this test owes the rest of the tree is that
        # the handshake *adopted* the stub's value instead of keeping the
        # conservative 0x400 default, and that the value is big enough for the
        # chunking in read_mem/write_mem to make progress.
        self.assertEqual(self.c.packet_size, int(self.c.features["PacketSize"], 16))
        self.assertGreaterEqual(self.c.packet_size, 0x1000)
        self.assertTrue(self.c.supports("qXfer:features:read"))
        self.assertTrue(self.c.supports("multiprocess"))
        self.assertTrue(self.c.supports("vContSupported"))

    def test_thread_list_is_one_per_hart_in_order(self):
        self.assertEqual(self.c.threads, ["p1.1", "p1.2", "p1.3", "p1.4"])

    def test_all_four_feature_annexes_were_followed(self):
        self.assertEqual(set(self.c.xml), {
            "target.xml", "riscv-64bit-cpu.xml", "riscv-64bit-fpu.xml",
            "riscv-64bit-virtual.xml", "riscv-csr.xml"})

    def test_core_register_numbering(self):
        self.assertEqual(self.c.regnum("zero"), 0)
        self.assertEqual(self.c.regnum("a0"), 10)
        self.assertEqual(self.c.regnum("pc"), 32)

    def test_csrs_are_present_and_far_from_the_core_numbers(self):
        for name in ("priv", "mstatus", "mcause", "mepc", "mtval", "mie",
                     "mip", "satp", "mhartid"):
            self.assertTrue(self.c.has_reg(name), name)
        self.assertGreater(self.c.regnum("mcause"), 100)

    def test_harts_start_at_the_reset_vector(self):
        for hart in range(4):
            self.c.select(self.c.threads[hart], "g")
            self.assertEqual(self.c.read_reg(self.c.regnum("pc")), 0x1000)

    def test_initial_stop_reply(self):
        self.assertEqual(self.c.last_stop.signal, 5)
        self.assertEqual(self.c.last_stop.thread, "p1.1")

    def test_unmapped_memory_is_an_error_not_a_lie(self):
        with self.assertRaises(RspError):
            self.c.read_mem(0xDEAD_0000, 8)

    def test_unsupported_packet_is_distinguishable(self):
        with self.assertRaises(RspUnsupported):
            self.c.cmd(b"qPositronNeverHeardOfThis")

    def test_binary_X_is_unsupported_on_this_build(self):
        """Documented fact, not a wish: QEMU 10.1.0 has no `X` handler."""
        self.assertFalse(self.c._binary_writes())

    def test_read_all_covers_only_the_core_feature(self):
        vals = self.c.read_all()
        self.assertEqual(len(vals), 33)      # x0..x31 + pc
        self.assertEqual(vals[0], 0)
        self.assertEqual(vals[32], 0x1000)


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
class QemuMemoryTest(unittest.TestCase):
    RAM = 0x8000_0000

    def setUp(self):
        self.fix = QemuFixture()
        self.c = self.fix.client
        self.addCleanup(self.fix.close)

    def test_write_read_round_trip(self):
        blob = bytes(range(256)) * 2
        self.c.write_mem(self.RAM, blob)
        self.assertEqual(self.c.read_mem(self.RAM, len(blob)), blob)

    def test_write_read_spanning_several_packets(self):
        blob = bytes((i * 7 + 3) & 0xFF for i in range(5000))
        self.c.write_mem(self.RAM + 0x1000, blob)
        self.assertEqual(self.c.read_mem(self.RAM + 0x1000, len(blob)), blob)

    def test_bytes_needing_escapes_survive(self):
        blob = b"#$}*" * 64
        self.c.write_mem(self.RAM + 0x8000, blob)
        self.assertEqual(self.c.read_mem(self.RAM + 0x8000, len(blob)), blob)

    def test_zero_length_write_is_a_no_op(self):
        self.c.write_mem(self.RAM, b"sentinel")
        with mock.patch.object(self.c, "cmd", wraps=self.c.cmd) as send:
            self.c.write_mem(self.RAM, b"")
            send.assert_not_called()
        self.assertEqual(self.c.read_mem(self.RAM, 8), b"sentinel")

    def test_mmio_is_reachable_like_ram(self):
        # The 16550 at 0x1000_0000; reading LSR must not fault.
        self.assertEqual(len(self.c.read_mem(0x1000_0005, 1)), 1)


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
class QemuRegisterTest(unittest.TestCase):
    def setUp(self):
        self.fix = QemuFixture()
        self.c = self.fix.client
        self.addCleanup(self.fix.close)

    def test_per_hart_registers_are_independent(self):
        for hart in range(4):
            self.c.select(self.c.threads[hart], "g")
            self.c.write_reg(self.c.regnum("a0"), 0xA000 + hart)
        for hart in range(4):
            self.c.select(self.c.threads[hart], "g")
            self.assertEqual(self.c.read_reg(self.c.regnum("a0")), 0xA000 + hart)

    def test_mhartid_identifies_the_selected_thread(self):
        """The ground truth that `threads[n]` really is hart *n*."""
        for hart in range(4):
            self.c.select(self.c.threads[hart], "g")
            self.assertEqual(self.c.read_reg_named("mhartid"), hart)

    def test_csrs_readable_per_thread(self):
        for hart in range(4):
            self.c.select(self.c.threads[hart], "g")
            self.assertEqual(self.c.read_reg_named("priv"), 3)      # M-mode
            self.assertEqual(self.c.read_reg_named("mcause"), 0)
            self.assertEqual(self.c.read_reg_named("satp"), 0)

    def test_x0_stays_zero(self):
        self.c.select(self.c.threads[0], "g")
        self.c.write_reg(0, 0xFFFF)
        self.assertEqual(self.c.read_reg(0), 0)

    def test_nonexistent_register_number_errors(self):
        with self.assertRaises(RspError):
            self.c.read_reg(0x2710)


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
class VContScopeTest(unittest.TestCase):
    """**The** M0 experiment: what does `vCont;c:p1.N` actually resume?

    Four harts are parked in distinct increment loops, each writing its own
    counter word.  One thread is resumed.  If only its counter moves, `run` and
    `park` are genuinely per-hart at M0; if they all move, M0 can only start
    and stop the whole machine.
    """

    CODE = 0x8000_0000
    COUNTERS = 0x8000_2000
    SPREAD = 0x100

    def setUp(self):
        self.fix = QemuFixture()
        self.c = self.fix.client
        self.addCleanup(self.fix.close)
        self.arm()

    def arm(self):
        c = self.c
        c.write_mem(self.COUNTERS, b"\x00" * 64)
        for hart in range(4):
            base = self.CODE + hart * self.SPREAD
            c.write_mem(base, counting_loop(base, self.COUNTERS + hart * 8))
            c.select(c.threads[hart], "g")
            c.write_reg(c.regnum("pc"), base)

    def counters(self):
        raw = self.c.read_mem(self.COUNTERS, 32)
        return [int.from_bytes(raw[i * 8:i * 8 + 8], "little") for i in range(4)]

    def pcs(self):
        out = []
        for hart in range(4):
            self.c.select(self.c.threads[hart], "g")
            out.append(self.c.read_reg(self.c.regnum("pc")))
        return out

    def test_loops_are_installed_correctly(self):
        base = self.CODE
        self.assertEqual(self.c.read_mem(base, 24),
                         counting_loop(base, self.COUNTERS))
        self.assertEqual(self.counters(), [0, 0, 0, 0])

    def test_vcont_with_a_thread_resumes_only_that_vcpu(self):
        self.c.cont(self.c.threads[1])
        time.sleep(0.25)
        stop = self.c.stop_and_wait(5.0)
        self.assertIsNotNone(stop)
        counts = self.counters()
        self.assertGreater(counts[1], 1000, f"hart 1 never ran: {counts}")
        self.assertEqual([counts[0], counts[2], counts[3]], [0, 0, 0],
                         f"other harts advanced: {counts}")

    def test_a_different_single_hart(self):
        self.c.cont(self.c.threads[3])
        time.sleep(0.25)
        self.c.stop_and_wait(5.0)
        counts = self.counters()
        self.assertGreater(counts[3], 1000, counts)
        self.assertEqual(counts[:3], [0, 0, 0], counts)

    def test_vcont_without_a_thread_resumes_everything(self):
        self.c.cont()
        time.sleep(0.25)
        self.c.stop_and_wait(5.0)
        counts = self.counters()
        for hart, n in enumerate(counts):
            self.assertGreater(n, 1000, f"hart {hart} did not run: {counts}")

    def test_a_stop_stops_every_hart(self):
        """The asymmetry that shapes M0: resume is per-hart, stop is global."""
        self.c.cont()
        time.sleep(0.1)
        self.c.stop_and_wait(5.0)
        first = self.counters()
        time.sleep(0.2)
        self.assertEqual(self.counters(), first)


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
class VContUnderIcountTest(VContScopeTest):
    """The same experiment under `-icount`, which forces round-robin TCG.

    This test asserts the *broken* behaviour on purpose.  It is the tripwire
    for `MachineConfig.icount_shift = None`: if a future QEMU fixes round-robin
    partial resume, this test fails, and the default should be reconsidered.
    """

    def setUp(self):
        self.fix = QemuFixture(extra=("-icount", "shift=3"))
        self.c = self.fix.client
        self.addCleanup(self.fix.close)
        self.arm()

    def test_vcont_with_a_thread_resumes_only_that_vcpu(self):
        self.c.cont(self.c.threads[1])
        time.sleep(0.25)
        self.c.stop_and_wait(5.0)
        counts = self.counters()
        self.assertEqual(counts, [0, 0, 0, 0],
                         "round-robin TCG now resumes non-first vCPUs; "
                         "revisit MachineConfig.icount_shift")

    def test_a_different_single_hart(self):
        self.c.cont(self.c.threads[3])
        time.sleep(0.25)
        self.c.stop_and_wait(5.0)
        self.assertEqual(self.counters(), [0, 0, 0, 0])

    def test_the_first_vcpu_alone_does_run(self):
        self.c.cont(self.c.threads[0])
        time.sleep(0.25)
        self.c.stop_and_wait(5.0)
        counts = self.counters()
        self.assertGreater(counts[0], 1000, counts)
        self.assertEqual(counts[1:], [0, 0, 0], counts)


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
class QemuExecutionTest(unittest.TestCase):
    CODE = 0x8000_0000
    COUNTERS = 0x8000_2000

    def setUp(self):
        self.fix = QemuFixture()
        self.c = self.fix.client
        self.addCleanup(self.fix.close)
        self.c.write_mem(self.COUNTERS, b"\x00" * 64)
        self.c.write_mem(self.CODE, counting_loop(self.CODE, self.COUNTERS))
        self.c.select(self.c.threads[0], "g")
        self.c.write_reg(self.c.regnum("pc"), self.CODE)

    def test_single_step_advances_one_instruction(self):
        c = self.c
        c.step(c.threads[0])
        stop = c.wait_stop(5.0)
        self.assertIsNotNone(stop)
        self.assertEqual(stop.signal, 5)          # SIGTRAP
        c.select(c.threads[0], "g")
        self.assertEqual(c.read_reg(c.regnum("pc")), self.CODE + 4)

    def test_interrupt_reports_sigint(self):
        c = self.c
        c.cont(c.threads[0])
        time.sleep(0.05)
        stop = c.stop_and_wait(5.0)
        self.assertIsNotNone(stop)
        self.assertEqual(stop.signal, 2)          # SIGINT, not SIGTRAP
        self.assertEqual(stop.thread, "p1.1")

    def test_breakpoint_reports_sigtrap_at_the_breakpoint(self):
        c = self.c
        bp = self.CODE + 8
        c.insert_break(bp, 4)
        c.cont(c.threads[0])
        stop = c.wait_stop(5.0)
        self.assertIsNotNone(stop, "breakpoint never hit")
        self.assertEqual(stop.signal, 5)
        c.select(c.threads[0], "g")
        self.assertEqual(c.read_reg(c.regnum("pc")), bp)
        # QEMU sends no swbreak: key even though we offered swbreak+ — the pc
        # is the only evidence.  Assert it, so a future change is noticed.
        self.assertIsNone(stop.reason)
        c.remove_break(bp, 4)

    def test_removed_breakpoint_no_longer_fires(self):
        c = self.c
        bp = self.CODE + 8
        c.insert_break(bp, 4)
        c.remove_break(bp, 4)
        c.cont(c.threads[0])
        self.assertIsNone(c.wait_stop(0.3))
        c.resync()

    def test_a_guest_trap_is_not_a_stop_reply(self):
        """A fault enters mtvec; the stub says nothing.  M0's trap catcher
        therefore has to be a breakpoint, not a stop-reply subscription."""
        c = self.c
        trap = _ld(_T1, 0, 0).to_bytes(4, "little") + _jal(0, 0).to_bytes(4, "little")
        c.write_mem(self.CODE, trap)
        c.select(c.threads[0], "g")
        c.write_reg(c.regnum("pc"), self.CODE)
        c.cont(c.threads[0])
        self.assertIsNone(c.wait_stop(0.3))       # no event for the fault
        stop = c.resync(2.0)
        self.assertIsNotNone(stop)
        c.select(c.threads[0], "g")
        self.assertEqual(c.read_reg(c.regnum("pc")), 0)   # jumped to mtvec = 0
        self.assertNotEqual(c.read_reg_named("mcause"), 0)

    def test_commands_are_refused_while_a_hart_runs(self):
        c = self.c
        c.cont(c.threads[0])
        try:
            with self.assertRaises(RspBusy):
                c.read_mem(self.COUNTERS, 8)
        finally:
            c.stop_and_wait(5.0)

    def test_resync_recovers_a_running_machine(self):
        c = self.c
        c.cont(c.threads[0])
        time.sleep(0.05)
        self.assertIsNotNone(c.resync(5.0))
        self.assertFalse(c.running)
        self.assertGreater(int.from_bytes(c.read_mem(self.COUNTERS, 8), "little"), 0)

    def test_run_then_park_then_run_again(self):
        """`run`/`park` in M0's terms, twice, with state observed in between."""
        c = self.c
        c.cont(c.threads[0])
        time.sleep(0.1)
        c.stop_and_wait(5.0)
        first = int.from_bytes(c.read_mem(self.COUNTERS, 8), "little")
        c.cont(c.threads[0])
        time.sleep(0.1)
        c.stop_and_wait(5.0)
        second = int.from_bytes(c.read_mem(self.COUNTERS, 8), "little")
        self.assertGreater(first, 0)
        self.assertGreater(second, first)


@unittest.skipIf(NO_QEMU, "POSITRON_NO_QEMU is set")
class PuppetOnQemuTest(unittest.TestCase):
    """The stub above models QEMU's interrupt reply; this checks the model."""

    BASE = 0x8010_0000
    COUNTER = BASE + 0x100

    def setUp(self):
        from harness.rig.puppet import PuppetConfig, PuppetRig

        self.rig = PuppetRig.launch(PuppetConfig())
        self.addCleanup(self.rig.close)

    def _count(self) -> int:
        return int.from_bytes(self.rig.peek(self.COUNTER, 8), "little")

    def test_verbs_about_other_things_leave_a_running_hart_running(self):
        from harness.protocol.schema import Priv
        from harness.rig.puppet import HartState

        self.rig.poke(self.BASE, counting_loop(self.BASE, self.COUNTER))
        self.rig.run(1, self.BASE, {}, Priv.M)
        time.sleep(0.2)
        first = self._count()                      # a peek, while hart 1 runs
        self.assertEqual(self.rig._state[1], HartState.RUNNING)
        self.assertEqual(self.rig.poll_events(0.05), [],
                         "the puppet's own interrupt became an event")
        time.sleep(0.2)
        second = self._count()
        self.rig.regs(0)
        self.rig.sysreg("mhartid", hart=0)
        self.rig.poke(self.BASE + 0x200, b"\x00" * 8)
        time.sleep(0.2)
        third = self._count()
        self.assertGreater(first, 0)
        self.assertGreater(second, first, "the hart stopped counting after a peek")
        self.assertGreater(third, second, "the hart stopped counting after regs/sysreg/poke")
        snap = self.rig.park(1)
        self.assertTrue(self.BASE <= snap.pc < self.BASE + 24,
                        f"parked at 0x{snap.pc:x}, outside the loop it was running")


if __name__ == "__main__":
    unittest.main()
