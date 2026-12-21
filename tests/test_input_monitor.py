"""The observer sees frames, not guest memory. Re-run the same frozen estimator."""

import contextlib
import io
import os
import shutil
import struct
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from bench.input_lab import monitor
from bench.input_lab.replay import parse, replay
from bench.input_lab.wire import FRAME, Frame, Trial, checksum, packets

SAMPLES = Path(__file__).resolve().parents[1] / "bench/results/input-lab/v0.13.8"


def saved(name):
    return list(monitor.recorded(SAMPLES / f"{name}.frames"))


def complete(name):
    trial = Trial()
    for packet in reversed(saved(name)):
        trial.accept(Frame.read(packet))
    return trial


class Transport(unittest.TestCase):
    def test_duplicates_gaps_conflicts_and_trials(self):
        raw = saved("usb")
        trial = Trial()
        for packet in raw[1:]:
            trial.accept(Frame.read(packet))
            trial.accept(Frame.read(packet))
        self.assertFalse(trial.complete())
        with self.assertRaisesRegex(ValueError, "Missing fragments"):
            replay(trial)
        first = Frame.read(raw[0])
        trial.accept(first)
        self.assertEqual(trial.contents(), complete("usb").contents())
        with self.assertRaisesRegex(ValueError, "Mixed trials"):
            trial.accept(replace(first, session=first.session ^ 1))
        with self.assertRaisesRegex(ValueError, "Conflicting fragment"):
            trial.accept(replace(first, data=b"!" * 80))
        with self.assertRaisesRegex(ValueError, "Conflicting status"):
            trial.accept(replace(first, cue=9))
        with self.assertRaisesRegex(ValueError, "grew"):
            trial.accept(replace(first, size=first.size + 1))
        with self.assertRaisesRegex(ValueError, "overflow"):
            trial.accept(replace(first, done=2))

    def test_growing_tail_and_old_fragment(self):
        final = Frame.read(saved("usb")[0])
        # The first cue ends immediately before the first recorded advance.
        size = final.data.index(b"\x80", 52)
        first = replace(final, cue=0, done=0, size=size, data=final.data[:size])
        trial = Trial()
        trial.accept(first)
        result = parse(trial.contents(), first.cue, final=False)
        self.assertEqual(result["awaiting"], "rest")
        self.assertEqual(result["reply"]["operation"], "USB ASYNC")
        self.assertNotIn("verdict", result)
        with self.assertRaisesRegex(ValueError, "no final"):
            replay(trial)
        trial.accept(final)
        trial.accept(first)
        self.assertFalse(trial.complete())
        self.assertEqual(trial.latest, final)
        self.assertEqual(trial.pages[0], final.data)

    def test_live_reports_change_without_a_new_cue(self):
        raw = saved("usb")[0]
        header = Frame.read(raw).data
        initial = header[: header.index(b"\x80", 52)]
        reader = monitor.Reader()
        with contextlib.redirect_stderr(io.StringIO()) as log:
            for count in (0, 1, 1, 3):
                data = initial + b"\x04\0\x03\0\0" * count
                page = raw[:10] + struct.pack("<IIBBH", len(data), 0, 0, 0, 0)
                page += data.ljust(80, b"\0")
                reader.observe(page + checksum(page))
        self.assertIn("rest reports 0", log.getvalue())
        self.assertEqual(log.getvalue().count("rest reports 1"), 1)
        self.assertIn("rest reports 3", log.getvalue())

    def test_live_wait_for_plug_is_not_a_refusal(self):
        raw = saved("usb")[0]
        data = b"\x42" + bytes(19) + b"\x05" + bytes(12) + b"WAIT FOR PLUG\0\0"
        page = (
            raw[:10]
            + struct.pack("<IIBBH", len(data), 0, 10, 0, 0)
            + data.ljust(80, b"\0")
        )
        reader = monitor.Reader()
        with contextlib.redirect_stderr(io.StringIO()) as log:
            reader.observe(page + checksum(page))
        self.assertIn("Waiting for one new USB mouse", log.getvalue())
        self.assertFalse(reader.finished)
        for other in (b"\x41" + data[1:], data + b"x", data[:-2]):
            with self.assertRaises(ValueError):
                parse(other, 10, final=False)
        with self.assertRaises(ValueError):
            parse(data, 10, final=True)

    def test_wire_format_and_serial_resynchronization(self):
        raw = saved("bound")[0]
        bad = raw[:-1] + bytes([raw[-1] ^ 1])
        with self.assertRaisesRegex(ValueError, "Torn"):
            Frame.read(bad)
        joined = raw + raw[4:11] + bad + raw[:10] + raw + raw
        for step in (1, 17, FRAME, 512):
            self.assertEqual(
                list(
                    packets(joined[i : i + step] for i in range(0, len(joined), step))
                ),
                [raw] * 3,
            )
        for pos, val in ((10, 0), (14, 1), (18, 11), (19, 4), (101, 99)):
            damaged = bytearray(raw[:-4])
            damaged[pos] = val
            with self.assertRaises(ValueError):
                Frame.read(bytes(damaged) + checksum(damaged))

    def test_keyboard_and_usb_roles(self):
        item = Frame.read(saved("bound")[0])
        cmd = item.command("3")
        self.assertEqual(len(cmd), 16)
        self.assertEqual(
            struct.unpack("<6sIBc", cmd[:12]), (b"PSIC01", item.session, 10, b"3")
        )
        self.assertEqual(cmd[-4:], checksum(cmd[:-4]))
        for phase in range(11):
            msg = replace(item, cue=phase)
            self.assertEqual(msg.command("reset")[11], ord("r"))
            for action in ("1", "4", "next", "l", "t", "esc", "quit", "reset now"):
                if (phase == 10 and action in ("1", "4")) or (
                    phase < 7 and action == "next"
                ):
                    self.assertEqual(len(msg.command(action)), 16)
                else:
                    with self.assertRaises(ValueError):
                        msg.command(action)

    @unittest.skipUnless(os.name == "posix", "local serial terminal")
    def test_real_raw_tty_keeps_binary_data_and_restores_settings(self):
        import termios

        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        before = termios.tcgetattr(slave)
        raw = saved("bound")[0]
        with (
            monitor.serial(os.ttyname(slave)) as fd,
            contextlib.redirect_stderr(io.StringIO()),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            os.write(master, raw)
            capture = io.BytesIO()
            reader = monitor.Reader(output=capture, fd=fd)
            reader.observe(next(packets(monitor.receive(fd, None))))
            self.assertEqual(capture.getvalue(), raw)
            self.assertEqual(reader.result["reply"]["owner"], "BOUND")
            reader.command("reset")
            self.assertEqual(os.read(master, 16), Frame.read(raw).command("reset"))
        self.assertEqual(termios.tcgetattr(slave), before)

    def test_refused_connection_never_attempts_estimation(self):
        with patch("bench.input_lab.replay.verify", side_effect=AssertionError):
            result = replay(complete("bound"))
        self.assertEqual(result["reply"]["operation"], "OPEN BY DRIVER")
        self.assertEqual(result["reply"]["efi"], "800000000000000F")
        self.assertNotIn("verdict", result)
        self.assertNotIn("samples", result)
        self.assertEqual(result["i2c"], 2)
        self.assertEqual(result["hid"], 1)

    def test_unfinished_inventory_and_truncated_streams(self):
        report = complete("usb").contents()
        menu = parse(bytes(20), 10, final=False)
        self.assertEqual(menu["access"], "inventory")
        for n in (0, 19, 20, 21, 23, 48, 49, 54, 91, 149, len(report) - 1):
            with self.assertRaises(ValueError):
                parse(report[:n], 8)
        for body in (
            bytes(20),
            report + b"!",
            b"\x05" + report[1:],
            report[:33] + b"\x1b" + report[34:],
        ):
            with self.assertRaises(ValueError):
                parse(body, 8)


@unittest.skipUnless(shutil.which("cc"), "C compiler")
class RecordedDecisions(unittest.TestCase):
    def test_usb_and_qr_capture_match_and_identify_actor(self):
        usb = complete("peer")
        screen = complete("peer-qr")
        self.assertEqual(usb.latest.session, screen.latest.session)
        self.assertEqual(usb.contents(), screen.contents())
        data = replay(usb, reports=True)
        self.assertEqual(data["selected_by"], "USB")
        self.assertEqual(data["services"]["dbc"], 1)
        self.assertEqual(data["fields"], [[8, 8, 1], [16, 8, 1], [0, 1, 1]])
        self.assertEqual(len(data["reports"]), 30)
        self.assertEqual(
            [r["cause"] for r in data["decisions"]], ["USB"] * 6 + ["report"]
        )
        self.assertEqual(data["replay"], "matched")

    def test_replay_of_decisions_and_silence(self):
        for name, reason, number in [
            ("usb", "none", 30),
            ("pad", "none", 34),
            ("silent3", "silent", 0),
            ("silent4", "silent", 0),
            ("swapped", "wrong direction", 19),
            ("lost", "source or format changed", 29),
        ]:
            with self.subTest(name=name):
                result = replay(complete(name), reports=True)
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["selected_by"], "keyboard")
                self.assertEqual(len(result["reports"]), number)
                self.assertEqual(
                    result["verdict"], "passed" if reason == "none" else "stopped"
                )
                if name == "pad":
                    self.assertEqual(
                        result["fields"], [[31, 12, 1], [19, 12, -1], [16, 1, 1]]
                    )
                    self.assertEqual(result["decisions"][3]["next"], "hold")

    def test_wrong_button_or_invalid_field_is_refused(self):
        sample = bytearray(complete("usb").contents())
        i = sample.rindex(b"\x81\x08\0")
        sample[i + 7] ^= 1
        with self.assertRaisesRegex(ValueError, "disagree"):
            parse(bytes(sample), 8)
        pad = bytearray(complete("pad").contents())
        start = pad.index(b"\x06\x04\x06")
        pad[start + 3 : start + 5] = b"\xff\xff"
        with self.assertRaisesRegex(ValueError, "disagree"):
            parse(bytes(pad), 8)
