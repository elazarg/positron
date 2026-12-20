"""The physical tty is the same GatePort wire, without imaginary reset control."""

from __future__ import annotations

import os
import select
import socket
import tempfile
import termios
import threading
import time
import unittest
from unittest import mock

from harness.protocol import codec, schema
from harness.protocol.codec import Frame, FrameDecoder
from harness.protocol.schema import Kind, Nak, Verb
from harness.rig.factory import open_rig, parse_spec
from harness.rig.gateport import GatePortConfig, GatePortRig
from harness.rig.ttywire import SerialWire
from harness.verbs.api import CAP_RESET, Hello, RigClosed, VerbError


def _pty() -> tuple[int, int, str]:
    master, slave = os.openpty()
    return master, slave, os.ttyname(slave)


def _fill_until_it_pushes_back(wire: SerialWire) -> int:
    """Write until the line accepts nothing more, and stays that way.

    The kernel moves pty bytes between its buffers on its own schedule, so one
    refused write only means "not this instant". Full is when a single byte is
    refused several times running.
    """
    written = 0
    refusals = 0
    while refusals < 5:
        try:
            written += os.write(wire.fileno(), b"\0" * (4096 if not refusals else 1))
            refusals = 0
        except BlockingIOError:
            refusals += 1
            time.sleep(0.01)
    return written


class TestSerialWire(unittest.TestCase):
    def test_raw_bytes_cross_in_both_directions_and_settings_are_restored(self):
        master, slave, path = _pty()
        original = termios.tcgetattr(slave)
        wire = SerialWire(path, 115200)
        try:
            wire.settimeout(0.2)
            os.write(master, b"gate-to-mind")
            self.assertEqual(wire.recv(64), b"gate-to-mind")

            wire.sendall(b"mind-to-gate")
            ready, _, _ = select.select([master], [], [], 0.2)
            self.assertTrue(ready)
            self.assertEqual(os.read(master, 64), b"mind-to-gate")

            attrs = termios.tcgetattr(slave)
            self.assertFalse(attrs[3] & termios.ICANON)
            self.assertFalse(attrs[3] & termios.ECHO)
            self.assertEqual(attrs[2] & termios.CSIZE, termios.CS8)
        finally:
            wire.close()
            self.assertEqual(termios.tcgetattr(slave), original)
            os.close(master)
            os.close(slave)

    def test_read_timeout_matches_the_socket_shaped_contract(self):
        master, slave, path = _pty()
        wire = SerialWire(path)
        try:
            wire.settimeout(0.01)
            with self.assertRaises(socket.timeout):
                wire.recv(1)
        finally:
            wire.close()
            os.close(master)
            os.close(slave)

    def test_a_frame_that_outlasts_the_read_timeout_is_still_written_whole(self):
        # The largest frame is 4116 bytes: 357 ms at 115200 baud, against the
        # 50 ms receive timeout GatePortRig sets. A line that drains slower
        # than that must not abort the write in the middle of a frame.
        master, slave, path = _pty()
        wire = SerialWire(path, 115200)
        frame = bytes(range(256)) * 16 + b"tail-of-the-frame!!!"
        self.assertEqual(len(frame), schema.HEADER_LEN + schema.MAX_BODY)
        received = bytearray()
        try:
            wire.settimeout(0.05)
            # Fill the line until it pushes back, as a slow UART would.
            filler = _fill_until_it_pushes_back(wire)
            self.assertGreater(filler, 0)

            def slow_line() -> None:
                time.sleep(0.25)       # five read timeouts with nothing moving
                want = filler + len(frame)
                while len(received) < want:
                    if not select.select([master], [], [], 2.0)[0]:
                        return
                    received.extend(os.read(master, 65536))

            reader = threading.Thread(target=slow_line)
            reader.start()
            try:
                wire.sendall(frame)
            finally:
                reader.join()
            self.assertEqual(bytes(received[filler:]), frame)
        finally:
            wire.close()
            os.close(master)
            os.close(slave)

    def test_a_line_that_never_drains_is_a_timeout_that_says_how_far_it_got(self):
        master, slave, path = _pty()
        wire = SerialWire(path, 921600)
        try:
            wire.settimeout(0.05)
            wire.write_floor_s = 0.2       # do not wait a full second in a test
            _fill_until_it_pushes_back(wire)
            started = time.monotonic()
            with self.assertRaisesRegex(socket.timeout, r"0 of 64 bytes"):
                wire.sendall(b"x" * 64)
            self.assertLess(time.monotonic() - started, 2.0)
        finally:
            wire.close()
            os.close(master)
            os.close(slave)

    def test_the_tty_belongs_to_one_listener_at_a_time(self):
        # Two harnesses on one port each consume half of the other's replies.
        master, slave, path = _pty()
        first = SerialWire(path)
        try:
            with self.assertRaisesRegex(OSError, "in use|busy|Busy"):
                SerialWire(path)
        finally:
            first.close()
        # Released on close: the next session can have it.
        second = SerialWire(path)
        second.close()
        os.close(master)
        os.close(slave)

    def test_unknown_baud_is_refused_before_opening_the_device(self):
        with self.assertRaisesRegex(ValueError, "unsupported serial baud"):
            SerialWire("/definitely/not/a/tty", 12345)


class TestPhysicalGatePort(unittest.TestCase):
    def test_a_physical_hello_uses_the_existing_framed_protocol(self):
        workdir = self.enterContext(tempfile.TemporaryDirectory())
        master, slave, path = _pty()
        body = codec.encode_event(
            schema.Event.HELLO,
            gate_ver=2,
            nharts=4,
            boot_hart=1,
            gate_start=0x8000_0000,
            gate_len=0xF000,
            tick_us=100_000,
        )
        hello = codec.encode_frame(Kind.EVENT, int(schema.Event.HELLO), 0, body)

        def boot_board() -> None:
            time.sleep(0.03)
            os.write(master, b"HSS noise before POSITRON\n" + hello)

        thread = threading.Thread(target=boot_board)
        thread.start()
        rig = GatePortRig(GatePortConfig(
            serial_path=path, workdir=workdir, timeout=1.0, keepalive_s=0.0,
        ))
        try:
            got = rig.hello()
            self.assertEqual(got.backend, "gateport-serial")
            self.assertEqual(got.boot_hart, 1)
            self.assertEqual(got.nharts, 4)
            self.assertGreater(rig._dec.dropped, 0)
            self.assertNotIn(CAP_RESET, rig.capabilities)
            with self.assertRaisesRegex(RigClosed, "reset is not wired"):
                rig.reset()
        finally:
            rig.close()
            thread.join()
            os.close(master)
            os.close(slave)
        with open(os.path.join(workdir, "port.bin"), "rb") as log:
            self.assertIn(hello, log.read())  # explicit paths survive close

    def test_keepalive_observes_the_reported_physical_boot_hart(self):
        rig = GatePortRig(GatePortConfig(serial_path="/dev/null", keepalive_s=0.001))
        rig._hello = Hello(
            proto_ver=2,
            gate_ver=3,
            nharts=4,
            boot_hart=1,
            gate_start=0x8000_0000,
            gate_len=0xF000,
            dtb_addr=0,
            dtb_len=0,
            tick_us=schema.TICK_DEFAULT_US,
        )
        gate = FakeGate()
        rig._sock = gate
        rig._last_sent = time.monotonic() - 1
        self.assertTrue(rig._keepalive())
        self.assertEqual(gate.verbs(), [Verb.SYSREG])
        read = codec.decode_cmd(Verb.SYSREG, gate.commands[0].body)
        self.assertEqual((read["hart"], read["csr"], read["rw"]), (1, 0xF14, "r"),
                         "a keepalive is a read of a read-only register, nothing else")
        rig.poll_events(0.0)
        self.assertEqual(rig.lease_status()["answered"], 1)

    def test_factory_requires_an_explicit_tty(self):
        self.assertEqual(
            parse_spec("serial:path=/dev/ttyUSB0,baud=115200"),
            ("serial", {"path": "/dev/ttyUSB0", "baud": "115200"}),
        )
        with self.assertRaisesRegex(ValueError, "needs path="):
            open_rig("serial")


class FakeGate:
    """A gate modelled at the wire, with the one behaviour these tests are about.

    It hears frames, answers them, remembers when it last heard one, and parks
    every hart once `UNREACHABLE_TICKS` watchdog periods pass in silence -
    `gate/src/trap.rs::watchdog`, reduced to what an operator can observe. The
    clock is injected so a test can say "ten minutes passed" without waiting.
    """

    def __init__(self, clock=time.monotonic, tick_us: int = schema.TICK_DEFAULT_US):
        self.clock = clock
        self.tick_us = tick_us
        self.decoder = FrameDecoder()
        self.to_host = bytearray()
        self.commands: list[Frame] = []
        self.last_heard = clock()
        self.parked_at: float | None = None
        #: Hear frames but answer none of them.
        self.mute = False
        #: The peer has gone: reads return end-of-stream, as a socket's do.
        self.eof = False
        #: Per-verb overrides: `answers[Verb.X] = lambda frame: bytes`.
        self.answers: dict[Verb, object] = {}
        self.memory: dict[int, bytes] = {}

    @property
    def window(self) -> float:
        return (self.tick_us / 1e6) * schema.UNREACHABLE_TICKS

    def watchdog(self) -> None:
        if self.parked_at is None and self.clock() - self.last_heard > self.window:
            self.parked_at = self.clock()

    @property
    def parked(self) -> bool:
        self.watchdog()
        return self.parked_at is not None

    def verbs(self) -> list[Verb]:
        return [Verb(frame.op) for frame in self.commands]

    def emit(self, event: schema.Event, **fields) -> None:
        self.to_host += codec.encode_frame(
            Kind.EVENT, int(event), 0, codec.encode_event(event, **fields))

    # -- the four socket-shaped operations GatePortRig needs ---------------

    def settimeout(self, timeout) -> None:
        pass

    def sendall(self, data: bytes) -> None:
        for frame in self.decoder.feed(data):
            self.watchdog()
            self.last_heard = self.clock()
            self.commands.append(frame)
            if not self.mute:
                self.to_host += self._answer(frame)

    def recv(self, length: int) -> bytes:
        if self.to_host:
            out = bytes(self.to_host[:length])
            del self.to_host[:length]
            return out
        if self.eof:
            return b""
        raise socket.timeout("the gate is quiet")

    def close(self) -> None:
        self.eof = True

    def _answer(self, frame: Frame) -> bytes:
        verb = Verb(frame.op)
        custom = self.answers.get(verb)
        if custom is not None:
            return custom(frame)
        if verb is Verb.PEEK:
            want = codec.decode_cmd(verb, frame.body)
            data = self.memory.get(want["addr"], b"").ljust(want["length"], b"\0")
            value = data[:want["length"]]
        elif verb is Verb.SYSREG:
            value = 0
        elif verb is Verb.TICK:
            value = codec.decode_cmd(verb, frame.body)["period_us"]
            self.tick_us = value
        else:
            value = None
        return codec.encode_frame(
            Kind.REPLY, frame.op, frame.tag, codec.encode_reply(verb, value))


def hello_for(gate: FakeGate, **over) -> Hello:
    fields = dict(
        proto_ver=schema.PROTO_VERSION, gate_ver=3, nharts=4, boot_hart=0,
        gate_start=0x8000_0000, gate_len=0xF000, dtb_addr=0, dtb_len=0,
        tick_us=gate.tick_us, backend="gateport-serial",
    )
    fields.update(over)
    return Hello(**fields)


def rig_on(gate, **cfg) -> GatePortRig:
    """A real `GatePortRig` whose wire is `gate` instead of a tty."""
    cfg.setdefault("timeout", 1.0)
    rig = GatePortRig(GatePortConfig(serial_path="/dev/null", **cfg))
    rig._sock = gate
    if isinstance(gate, FakeGate):
        rig._hello = hello_for(gate)
    return rig


class TestPollNeverOutlastsItsTimeout(unittest.TestCase):
    """`Rig.poll_events`: "Never blocks longer than `timeout`"."""

    def test_a_zero_timeout_poll_does_not_wait_for_the_keepalive_answer(self):
        gate = FakeGate()
        gate.mute = True
        rig = rig_on(gate, timeout=1.5, keepalive_s=0.001)
        rig._last_sent = time.monotonic() - 5
        started = time.monotonic()
        self.assertEqual(rig.poll_events(0.0), [])
        self.assertLess(time.monotonic() - started, 0.3,
                        "a non-blocking poll waited for a keepalive answer")
        self.assertEqual(gate.verbs(), [Verb.SYSREG], "but the read was still sent")

    def test_a_zero_timeout_poll_does_not_queue_behind_another_port_user(self):
        gate = FakeGate()
        rig = rig_on(gate, keepalive_s=0.0)
        gate.emit(schema.Event.IRQ, n=7, hart=1)
        rig._pump(0.0)
        release = threading.Event()
        held = threading.Event()

        def another_user() -> None:
            with rig._port_lock:
                held.set()
                release.wait(2.0)

        thread = threading.Thread(target=another_user)
        thread.start()
        try:
            self.assertTrue(held.wait(1.0))
            started = time.monotonic()
            events = rig.poll_events(0.0)
            elapsed = time.monotonic() - started
        finally:
            release.set()
            thread.join()
        self.assertLess(elapsed, 0.3)
        self.assertEqual([event.name for event in events], ["irq"],
                         "what was already queued is still delivered")

    def test_a_long_poll_keeps_renewing_instead_of_going_silent(self):
        gate = FakeGate(tick_us=1_000)  # a 100 ms backstop window
        rig = rig_on(gate)
        self.assertLess(rig.keepalive_interval, gate.window)
        rig.poll_events(0.5)
        self.assertFalse(gate.parked, "a poll five windows long parked the machine")
        self.assertGreaterEqual(rig.keepalive_count, 4)

    def test_a_keepalive_answer_is_never_delivered_as_a_verb_answer(self):
        gate = FakeGate()
        rig = rig_on(gate, keepalive_s=0.001)
        gate.memory[0x1000] = b"\xaa\xbb\xcc\xdd"
        gate.mute = True
        rig._last_sent = time.monotonic() - 5
        rig.poll_events(0.0)          # keepalive sent, still unanswered
        gate.mute = False
        gate.to_host += gate._answer(gate.commands[-1])  # it answers late
        self.assertEqual(rig.peek(0x1000, 4), b"\xaa\xbb\xcc\xdd")
        self.assertEqual(rig.keepalive_count, 1)


class TestPortLossIsNamed(unittest.TestCase):
    def _pair(self, **cfg):
        ours, theirs = socket.socketpair()
        ours.settimeout(0.05)
        rig = rig_on(ours, **cfg)
        self.addCleanup(ours.close)
        return rig, theirs

    def test_end_of_stream_during_a_verb_is_a_dropped_port_not_a_timeout(self):
        rig, theirs = self._pair(timeout=3.0)

        def hear_then_leave() -> None:
            # Read the command first: closing a socket with unread data is a
            # reset, and a reset was already reported correctly. A clean close
            # is the case that used to look like silence.
            theirs.recv(4096)
            theirs.close()

        closer = threading.Timer(0.1, hear_then_leave)
        closer.start()
        started = time.monotonic()
        try:
            with self.assertRaisesRegex(RigClosed, "port dropped"):
                rig.peek(0x8000_0000, 4)
        finally:
            closer.join()
        self.assertLess(time.monotonic() - started, 1.0,
                        "end of stream was spun on until the verb timeout")

    def test_end_of_stream_while_polling_is_reported(self):
        rig, theirs = self._pair(keepalive_s=0.0)
        theirs.close()
        with self.assertRaisesRegex(RigClosed, "port dropped"):
            rig.poll_events(0.0)

    def test_a_quiet_port_is_still_only_quiet(self):
        rig, theirs = self._pair(keepalive_s=0.0)
        self.addCleanup(theirs.close)
        self.assertEqual(rig.poll_events(0.05), [])


class TestPartialPoke(unittest.TestCase):
    def test_record_the_acknowledged_prefix_before_the_failing_chunk(self):
        from harness.transcript.record import sha256
        from harness.transcript.writer import Transcript, read_transcript
        from harness.verbs.transcribe import TranscribingRig

        for lost_reply in (False, True):
            gate = FakeGate()
            addr = 0x8000_0000
            pieces = [bytes([n]) * schema.MAX_PAYLOAD for n in range(3)]

            def write(frame: Frame, *, gate=gate, lost_reply=lost_reply):
                request = codec.decode_cmd(Verb.POKE, frame.body)
                if len(gate.commands) == 3 and not lost_reply:
                    return codec.encode_frame(Kind.NAK, Nak.GATE_RANGE, frame.tag)
                gate.memory[request["addr"]] = request["data"]
                if len(gate.commands) == 3:
                    gate.eof = True  # the write landed but there is no acknowledgement
                    return b""
                return codec.encode_frame(Kind.REPLY, Verb.POKE, frame.tag)

            with self.subTest(lost_reply=lost_reply), tempfile.TemporaryDirectory() as tmp:
                gate.answers[Verb.POKE] = write
                path = os.path.join(tmp, "session.jsonl")
                with Transcript(path) as log:
                    rig = TranscribingRig(rig_on(gate), log)
                    with self.assertRaises(RigClosed if lost_reply else VerbError) as caught:
                        rig.poke(addr, b"".join(pieces))
                self.assertEqual(caught.exception.poke_progress, (8160, 12240))
                self.assertIn("8160 of 12240", str(caught.exception))
                if not lost_reply:
                    self.assertTrue(caught.exception.report().startswith("PARTIAL"))
                self.assertEqual(list(gate.memory.values()), pieces if lost_reply else pieces[:2])
                self.assertEqual(len(gate.commands), 3)
                records = [r for r in read_transcript(path) if r.dir == "cmd"]
                self.assertEqual([r.ok for r in records], [True, True, False])
                self.assertEqual(records[-1].error, "rig-closed" if lost_reply else "gate_range")
                for i, record in enumerate(records):
                    self.assertEqual(record.args["addr"], addr + i * schema.MAX_PAYLOAD)
                    self.assertEqual(record.args["data"]["sha256"], sha256(pieces[i]))


class TestTornReply(unittest.TestCase):
    def test_gate_recovers_a_tagged_answer_with_and_without_ticks(self):
        class Wire(FakeGate):
            def __init__(self, ticks):
                self.now = 100.0
                self.ticks = ticks
                super().__init__(clock=lambda: self.now)

            def recv(self, length: int) -> bytes:
                self.now += 0.1
                if self.ticks:
                    self.emit(schema.Event.TICK, count=1, running_mask=0)
                return super().recv(length)

        for ticks in (False, True):
            gate = Wire(ticks)
            with self.subTest(ticks=ticks), mock.patch(
                    "harness.rig.gateport.time.monotonic", side_effect=gate.clock):
                torn = codec.encode_frame(
                    Kind.REPLY, Verb.PEEK, 0, bytes(schema.MAX_PAYLOAD))[:schema.HEADER_LEN]
                gate.to_host += torn
                gate.to_host += codec.encode_frame(Kind.REPLY, Verb.PEEK, 999, b"late")
                gate.to_host += codec.encode_frame(Kind.REPLY, Verb.SYSREG, 1, bytes(8))
                gate.memory[0x8000_0000] = b"live"
                rig = rig_on(gate, keepalive_s=0.0, timeout=10.0)
                self.assertEqual(rig.peek(0x8000_0000, 4), b"live")
                self.assertLess(gate.now, 102.0)
                self.assertEqual(gate.verbs(), [Verb.PEEK])
                self.assertEqual((rig._dec.torn, rig._dec.dropped), (1, len(torn)))
                self.assertEqual(bool(rig._events), ticks)

    def test_slow_uart_gets_time_for_a_maximum_frame(self):
        rig = rig_on(FakeGate(), baud=9600, timeout=10.0)
        embedded = codec.encode_frame(Kind.REPLY, Verb.PEEK, 1, b"inner")
        body = embedded.ljust(schema.MAX_PAYLOAD, b"x")
        full = codec.encode_frame(Kind.REPLY, Verb.PEEK, 2, body)
        with mock.patch("harness.rig.gateport.time.monotonic", return_value=100.0) as clock:
            self.assertFalse(rig._frames(full[:100]))
            clock.return_value += 4.2
            self.assertFalse(rig._frames(b""))
            self.assertEqual(rig._frames(full[100:]), FrameDecoder().feed(full))


class TestRefusalsKeepTheirOwnNames(unittest.TestCase):
    def test_an_unknown_nak_is_reported_as_unknown(self):
        gate = FakeGate()
        gate.answers[Verb.PEEK] = lambda frame: codec.encode_frame(
            Kind.NAK, 200, frame.tag, codec.encode_nak(Nak.BAD_ARGS, 0x55))
        rig = rig_on(gate, keepalive_s=0.0)
        with self.assertRaises(VerbError) as caught:
            rig.peek(0x8000_0000, 4)
        reason = caught.exception.reason
        self.assertNotEqual(reason, Nak.BAD_ARGS,
                            "a reason this harness does not know was relabelled")
        self.assertEqual(int(reason), 200)
        self.assertEqual(reason.name.lower(), "unknown_nak_200")
        self.assertEqual(caught.exception.detail, 0x55)

    def test_a_known_nak_keeps_its_reason(self):
        gate = FakeGate()
        gate.answers[Verb.PEEK] = lambda frame: codec.encode_frame(
            Kind.NAK, int(Nak.GATE_RANGE), frame.tag, codec.encode_nak(Nak.GATE_RANGE))
        rig = rig_on(gate, keepalive_s=0.0)
        with self.assertRaises(VerbError) as caught:
            rig.peek(0x8000_0000, 4)
        self.assertIs(caught.exception.reason, Nak.GATE_RANGE)

    def test_a_malformed_reply_is_a_protocol_error_naming_the_verb(self):
        gate = FakeGate()
        gate.answers[Verb.SYSREG] = lambda frame: codec.encode_frame(
            Kind.REPLY, frame.op, frame.tag, b"\x01\x02\x03")
        rig = rig_on(gate, keepalive_s=0.0)
        with self.assertRaisesRegex(codec.ProtocolError, "sysreg"):
            rig.sysreg("mhartid")

    def test_a_malformed_nak_is_a_protocol_error(self):
        gate = FakeGate()
        gate.answers[Verb.PEEK] = lambda frame: codec.encode_frame(
            Kind.NAK, int(Nak.BAD_ARGS), frame.tag, b"\x01\x02\x03")
        rig = rig_on(gate, keepalive_s=0.0)
        with self.assertRaises(codec.ProtocolError):
            rig.peek(0x8000_0000, 4)


class TestResetForgetsThePreviousMachine(unittest.TestCase):
    def test_reset_does_not_judge_the_new_machine_by_the_old_heartbeat(self):
        gate = FakeGate()
        rig = GatePortRig(GatePortConfig(timeout=1.0, keepalive_s=0.0))
        rig._sock = gate
        rig._hello = hello_for(gate)
        rig._last_tick = time.monotonic() - 3600   # the old machine's last tick
        rig._last_sent = time.monotonic() - 3600

        def boot_again() -> Hello:
            rig._sock = gate
            rig._hello = hello_for(gate)
            return rig._hello

        rig.close = lambda: None      # type: ignore[method-assign]
        rig.hello = boot_again        # type: ignore[method-assign]
        rig.reset()
        self.assertEqual(rig._last_tick, 0.0)
        self.assertEqual(rig.poll_events(0.0), [],
                         "a fresh machine was declared dead by a stale heartbeat")


class TestDeviceTreeIsBounded(unittest.TestCase):
    ADDR = 0x8700_0000

    def _rig(self, header: bytes):
        gate = FakeGate()
        gate.memory[self.ADDR] = header
        rig = rig_on(gate, keepalive_s=0.0)
        rig._hello = hello_for(gate, dtb_addr=self.ADDR)
        return rig, gate

    def test_a_header_claiming_four_gigabytes_is_not_peeked(self):
        rig, gate = self._rig(b"\xd0\x0d\xfe\xed" + (0xFFFF_FFFF).to_bytes(4, "big"))
        self.assertIsNone(rig.dtb)
        self.assertLessEqual(len(gate.commands), 1,
                             "the header's own length claim was trusted")
        self.assertIn("0xffffffff", rig.describe())

    def test_a_header_too_small_to_be_a_tree_is_not_parsed(self):
        rig, gate = self._rig(b"\xd0\x0d\xfe\xed" + (8).to_bytes(4, "big"))
        self.assertIsNone(rig.dtb)
        self.assertLessEqual(len(gate.commands), 1)


class TestTheLeaseDiesWithTheSessionProcess(unittest.TestCase):
    """`./positron shell` as a real process, on a pty, against a modelled gate.

    The human never types: stdin is an open pipe with nothing in it. While the
    process lives the modelled gate keeps hearing it. Then the process is
    killed outright, and the only thing that changes is that the frames stop.
    """

    #: A 10 ms watchdog period: one second of silence parks the machine.
    TICK_US = 10_000

    def test_quiet_input_keeps_the_machine_and_a_killed_process_loses_it(self):
        import subprocess
        import sys
        import tempfile
        import tty

        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        master, slave, path = _pty()
        tty.setraw(slave)   # no echo of the board's own bytes before the shell opens it
        gate = FakeGate(tick_us=self.TICK_US)
        hello = codec.encode_frame(
            Kind.EVENT, int(schema.Event.HELLO), 0,
            codec.encode_event(schema.Event.HELLO, gate_ver=3, nharts=4, boot_hart=0,
                               gate_start=0x8000_0000, gate_len=0xF000,
                               tick_us=self.TICK_US))
        stop = threading.Event()

        def board() -> None:
            ticks = 0
            while not stop.is_set():
                if select.select([master], [], [], 0.01)[0]:
                    try:
                        gate.sendall(os.read(master, 65536))
                    except OSError:
                        pass   # the shell closed its end; keep the watchdog running
                if not gate.commands:
                    gate.to_host += hello     # until the shell is there to hear it
                ticks += 1
                gate.watchdog()
                gate.emit(schema.Event.TICK, count=ticks, running_mask=0b10)
                out, gate.to_host = bytes(gate.to_host), bytearray()
                try:
                    os.write(master, out)
                except OSError:
                    pass

        thread = threading.Thread(target=board)
        with tempfile.TemporaryDirectory() as workdir:
            proc = subprocess.Popen(
                [sys.executable, os.path.join(repo, "positron"), "shell",
                 "--backend", f"serial:path={path},timeout=5", "--workdir", workdir],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                cwd=repo)
            thread.start()
            try:
                deadline = time.monotonic() + 20.0
                while not gate.commands and time.monotonic() < deadline:
                    self.assertIsNone(proc.poll(), "the shell exited before it spoke")
                    time.sleep(0.05)
                self.assertTrue(gate.commands, "the shell never reached its prompt")

                # Three windows of a human saying nothing at all.
                time.sleep(3 * gate.window)
                self.assertIsNone(proc.poll(), "the shell is still waiting for input")
                self.assertFalse(gate.parked, "quiet human input alone parked the machine")
                renewals = len(gate.commands)
                self.assertGreaterEqual(renewals, 6)
                self.assertEqual(set(gate.verbs()), {Verb.SYSREG})
                for frame in gate.commands:
                    read = codec.decode_cmd(Verb.SYSREG, frame.body)
                    self.assertEqual((read["csr"], read["rw"]), (0xF14, "r"),
                                     "an idle session sent something other than a read")

                proc.kill()            # the session process dies, mid-wait
                proc.wait(5.0)
                killed_at = time.monotonic()
                time.sleep(1.5 * gate.window)
                self.assertTrue(gate.parked, "a dead session went undetected")
                self.assertLessEqual(len(gate.commands), renewals + 1,
                                     "nothing renews a dead session's lease")
                self.assertLessEqual(gate.parked_at - killed_at, gate.window + 0.3)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(5.0)
                stop.set()
                thread.join()
                proc.stdin.close()
                proc.stderr.close()
                os.close(master)
                os.close(slave)


if __name__ == "__main__":
    unittest.main()
