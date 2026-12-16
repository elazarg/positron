"""Exercise a blind command with a real COMMAND.COM input read and no desktop input."""
import json
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock

from bench.operator import dos_worker
from harness.worlds.dos.tracking import digest, manifest
from harness.worlds.dos.watch import attribute, observed_launch
from worlds.dos.deep_check import Check as Gravity
from worlds.dos.prism_check import Check as Glass
from harness.worlds.dos.assist import Trial, delivery, packet, respond, resume, scene, short_path
from harness.worlds.dos.library import initialize, prepare
from harness.worlds.dos.media import ROOT, fat, mtools
from tests.test_dos import MEDIA, QEMU, available, scratch


def submit(trial, line, available=()):
    data = bytearray(512)
    data[:5] = b"PX1QC"
    data[70:70+len(line)] = line.encode()
    trial.message(data)
    while trial.probes:
        name = trial.receive()[6:].split(b"\0")[0].decode("ascii")
        trial.message(b"PX1Y" if name in available else b"PX1N")
    while trial.pages:
        assert trial.receive()[2:3] == b"V"


class PolicyTests(unittest.TestCase):
    def test_hold_timeout_escape_and_arm(self):
        with scratch() as folder:
            trial = Trial(folder, Mock())
            for command in ("ver", "dir", "DRIFT", "CLS"):
                submit(trial, command, {"C:\\PTOOLS\\DRIFT.COM"})
                self.assertIsNone(trial.pending)
            submit(trial, "NEWGAME")
            self.assertEqual(trial.receive(), packet(b"W"))
            trial.deadline = 0
            self.assertEqual(trial.receive(), packet(b"P"))
            self.assertEqual(scene(folder)["status"], "timed out")
            (folder / "arm").touch()
            submit(trial, "dir")
            self.assertEqual(trial.receive(), packet(b"W"))
            trial.message(b"PX1X")
            self.assertIsNone(trial.pending)
            self.assertFalse((folder / "arm").exists())
            with self.assertRaises(ValueError):
                respond(folder, trial.ticket, resume(None))

    def test_new_files_and_stale_replies(self):
        with scratch() as folder:
            trial = Trial(folder, Mock())
            path = folder / "test.com"
            path.write_bytes(bytes(700))
            submit(trial, "jump")
            data = delivery(path, "jump.com")
            with self.assertRaises(ValueError):
                respond(folder, 0, data)
            respond(folder, 1, data)
            with self.assertRaises(FileExistsError):
                respond(folder, 1, data)
            self.assertEqual([chr(trial.receive()[2]) for _ in range(5)], list("FBBCP"))
            submit(trial, "jump", {"C:\\JUMP.COM"})
            self.assertIsNone(trial.pending)
            self.assertIsNone(scene(folder)["pending"])
            submit(trial, "jump")
            self.assertEqual(trial.pending, 3)

    def test_only_relative_short_names_and_one_dos_line(self):
        for name in ("C:\\NAME", "NUL.COM", "../game", "space here", "a|b", "A\\CON", "a.txt.exe"):
            with self.assertRaises(ValueError):
                short_path(name)
        for text in ("", "first\rsecond", "x" * 127):
            with self.assertRaises(ValueError):
                resume(text)
        self.assertEqual(resume("echo ok"), packet(b"R", b"echo ok"))


@unittest.skipUnless(QEMU and MEDIA and available("xvfb-run", "xauth", "dosbox-x", "fusermount3", "timeout")
                     and os.access("/dev/fuse", os.R_OK | os.W_OK), "needs DOS media, QEMU, Xvfb and FUSE")
class LiveBoot(unittest.TestCase):
    def test_command_already_entered_when_program_is_created(self):
        with scratch() as root:
            mtools()
            drive, run = root / "drive", root / "log"
            initialize(drive)
            prepare(drive)
            image = drive / "C.IMG"
            # The private guest types GO using its own BIOS queue. No host
            # keystrokes, screen capture or preinstalled GO program.
            keys = root / "KEYS.COM"
            keys.write_bytes(b"".join(b"\xb9" + bytes((key, scan)) + b"\xb4\x05\xcd\x16"
                                      for key, scan in ((103, 34), (111, 24), (13, 28))) + b"\xcd\x20")
            startup = root / "AUTOEXEC.BAT"
            startup.write_bytes(fat(image, "mtype", "::/AUTOEXEC.BAT") +
                                b"SET TOKEN=unchanged\r\nCD \\GAMES\r\nC:\\KEYS.COM\r\n")
            fat(image, "mcopy", "-o", startup, keys, "::/")
            with subprocess.Popen(["xvfb-run", "-a", "timeout", "-k", "5", "20", sys.executable,
                                   "-m", "harness.worlds.dos", "--live", "--drive", drive, "--workdir", run],
                                  cwd=ROOT, env={**os.environ, "SDL_VIDEODRIVER": "x11",
                                                 "SDL_AUDIODRIVER": "dummy"}) as pc:
                folder = run / ".live"
                deadline = time.monotonic() + 15
                while pc.poll() is None and time.monotonic() < deadline:
                    if (folder / "scene.json").exists() and scene(folder)["pending"]:
                        break
                    time.sleep(.05)
                state = scene(folder)
                self.assertEqual(state["recent"][-1]["line"].lower(), "go")
                self.assertEqual(state["recent"][-1]["cwd"], "C:\\GAMES")
                first = dos_worker.observe(run, "instinct", set())
                dos_worker.apply(run, first, dict(action="begin", args=["Dock 17"], prediction="Keep dock 17"))
                while time.monotonic() < deadline and not scene(folder)["first"]:
                    time.sleep(.01)
                handoff = dos_worker.observe(run, "operator", set())["event"]
                self.assertEqual(handoff["first"]["text"], "Dock 17")
                source = root / "after"
                source.mkdir()
                # COMMAND.COM invokes this file twice from a batch. EXE telemetry
                # must identify its bytes each time, even under one shell ticket.
                (source / "TWICE.COM").write_bytes(b"\xcd\x20" + bytes(770))
                (source / "GO.BAT").write_bytes(
                    b"@echo off\r\nTWICE\r\nTWICE\r\necho %TOKEN% > RESULT.TXT\r\nOFF\r\n")
                (source / "DATA.BIN").write_bytes(bytes(range(256))*20)
                respond(folder, state["pending"], delivery(source, "GAMES"))
                self.assertEqual(pc.wait(timeout=15), 0)
            self.assertFalse(folder.exists())
            self.assertEqual(fat(image, "mtype", "::/GAMES/RESULT.TXT").strip(), b"unchanged")
            self.assertEqual(fat(image, "mtype", "::/GAMES/DATA.BIN"), (source / "DATA.BIN").read_bytes())
            with image.open("rb") as stream:
                stream.seek(4096)
                self.assertEqual(stream.read(512), bytes(512))
            log = (run / "transcript.jsonl").read_text()
            self.assertNotIn("unchanged", log)
            self.assertNotIn("Dock 17", log)
            journal = dos_worker.recent(run / "interventions.jsonl")
            executions = [a for a in journal if a["event"] == "EXEC requested"]
            self.assertEqual([a["launch"] for a in executions], [1, 2])
            self.assertEqual(executions[0]["revision"], digest((source / "TWICE.COM").read_bytes()))
            self.assertNotIn("C:\\\\GAMES", log)
            lines = [json.loads(x)["args"] for x in log.splitlines()]
            final = next(a["state"] for a in lines if a.get("text") == "PC stopped")
            self.assertEqual(final["opens"], 1)
            self.assertEqual(sum(a.get("text") == "DOS command released" for a in lines), 1)


class ContinuityTests(unittest.TestCase):
    def test_instinct_commits_and_followup_can_hold_an_existing_command(self):
        with scratch() as root:
            folder = root / ".live"
            folder.mkdir()
            trial = Trial(folder, Mock(), root)
            submit(trial, "chart")
            first = dos_worker.observe(root, "instinct", set())
            self.assertIsNone(dos_worker.observe(root, "operator", set()))
            dos_worker.apply(root, first, dict(action="run", args=["echo dock 17"], prediction="Dock 17"))
            self.assertEqual(trial.receive(), resume("echo dock 17"))
            trial.message(b"PX1TC" + bytes(507))
            next_step = dos_worker.observe(root, "operator", set())
            self.assertIn("Dock 17", [a.get("expect") for a in next_step["history"]])
            dos_worker.apply(root, next_step, dict(action="promise", args=["dir"], prediction="Keep dock 17"))
            submit(trial, "ver")
            submit(trial, "DIR /W")
            self.assertEqual(scene(folder)["recent"][-1]["promise"]["expect"], "Keep dock 17")
            self.assertEqual(trial.pending, 3)
            trial.message(b"PX1X")
            submit(trial, "dir")
            self.assertIsNone(trial.pending)

    def test_late_or_invalid_instinct_cannot_win_or_extend_deadline(self):
        with scratch() as root:
            folder = root / ".live"
            folder.mkdir()
            trial = Trial(folder, Mock(), root)
            submit(trial, "chart")
            first = dos_worker.observe(root, "instinct", set())
            with self.assertRaises(ValueError):
                dos_worker.apply(root, first, dict(action="begin", args=["one\ntwo"], prediction="Dock 17"))
            trial.started -= 2
            trial.publish("held")
            with self.assertRaises(ValueError):
                dos_worker.apply(root, first, dict(action="run", args=["dir"], prediction="too late"))
            op = dos_worker.observe(root, "operator", set())
            self.assertEqual(op["event"]["request"], first["event"]["request"])
            trial.deadline = 0
            trial.publish("held")
            with self.assertRaises(ValueError):
                dos_worker.apply(root, op, dict(action="run", args=["ver"], prediction="Too late"))
            self.assertEqual(trial.receive(), packet(b"P"))

    def test_printed_line_survives_timeout_and_late_replacement(self):
        with scratch() as folder:
            trial = Trial(folder, Mock())
            submit(trial, "chart")
            respond(folder, 1, "Dock 17", opening=True, expect="Keep dock 17")
            self.assertEqual(trial.receive(), packet(b"I", b"Dock 17"))
            self.assertEqual(trial.receive(), packet(b"W"))
            with self.assertRaises(ValueError):
                respond(folder, 1, "Dock 22", opening=True)
            with self.assertRaises(ValueError):
                respond(folder, 1, bytes(4000), preview=True)
            trial.deadline = 0
            trial.receive()
            history = dos_worker.recent(trial.track.receipts)
            self.assertEqual(history[-2]["text"], "Dock 17")
            self.assertEqual(history[-1]["event"], "operator timeout")

    def test_dos_close_error_and_changed_binary_do_not_inherit_approval(self):
        with scratch() as root:
            folder = root / ".live"
            folder.mkdir()
            trial = Trial(folder, Mock(), root)
            program = root / "test.com"
            program.write_bytes(b"data")
            for i in (1, 2):
                submit(trial, "jump")
                respond(folder, i, delivery(program, "jump.com"))
                self.assertEqual([chr(trial.receive()[2]) for _ in range(3)], list("FBC"))
                self.assertFalse(manifest(root))
                if i == 1:
                    trial.message(b"PX1E")
                else:
                    trial.receive()
            self.assertEqual(manifest(root)["C:\\JUMP.COM"]["revision"], digest(b"data"))
            reopened = Trial(folder, Mock(), root)
            reopened.message(b"PX1LC" + bytes(65) + b"JUMP.COM\0")
            self.assertEqual(reopened.receive(), packet(b"H"))
            reopened.message(b"PX1B\x04\0fake")
            reopened.message(b"PX1Z")
            self.assertIsNone(reopened.track.active)
            self.assertEqual(dos_worker.recent(reopened.track.receipts)[-1]["event"], "revision mismatch")
            # An observer reads the same receipts. It cannot credit the registered program.
            changed = observed_launch(root, reopened.ticket)
            self.assertEqual(changed, dict(launch=None, revision=None, instance=None))
            with self.assertRaisesRegex(ValueError, "different bytes"):
                attribute(digest(b"data"), changed)
            # The registered bytes read again are a numbered launch with its own identity.
            reopened.message(b"PX1LC" + bytes(65) + b"JUMP.COM\0")
            self.assertEqual(reopened.receive(), packet(b"H"))
            reopened.message(b"PX1B\x04\0data")
            reopened.message(b"PX1Z")
            launch = dos_worker.recent(reopened.track.receipts)[-2]
            self.assertEqual(launch["event"], "EXEC requested")
            seen = observed_launch(root, reopened.ticket, 1)
            self.assertEqual(seen, dict(launch=1, revision=digest(b"data"),
                                        instance=f"EXEC 1 at {launch['time']!r}"))
            self.assertEqual(attribute(digest(b"data"), seen), "observed")
            self.assertIsNone(observed_launch(root, reopened.ticket, 2))

    def test_sentry_crossing_and_descent_are_distinct(self):
        def board(enemy):
            def pixel(x, y):
                cell = (x-10)//10, (y-16)//10
                if cell == enemy:
                    return 0xff5555
                return 0 if cell == (7, 12) else 0x555555
            return Mock(pixel=pixel)

        old, fixed = Gravity(), Gravity()
        for check in (old, fixed):
            self.assertEqual(check(board((7, 11)), 0)["status"], "observing")
        self.assertEqual(old(board((8, 11)), .12)["status"], "failed")
        frame = fixed(board((7, 12)), .12)
        self.assertEqual((frame["status"], frame["descents"]), ("observing", 1))
        self.assertEqual(fixed(Mock(pixel=lambda x, y: 0), .2)["status"], "unrecognized")
        banner = Mock(pixel=lambda x, y: 0 if 79 <= y <= 100 else 0x555555)
        self.assertEqual(fixed(banner, 1)["reason"], "board covered")

    def test_brick_count_and_stalled_ball(self):
        def pixel(x, y):
            if y == 13:
                return 0x5555ff
            if y == 184 and 12 <= x < 56:
                return 0x55ffff
            if (x, y) == (8, 100):
                return 0xffff55
            return 0
        check = Glass()
        board = Mock(pixel=pixel)
        self.assertEqual(check(board, .01)["status"], "observing")
        self.assertEqual(check(board, 1)["status"], "failed")

    @unittest.skipUnless(available("nasm"), "needs nasm")
    def test_operator_cargo_builds(self):
        with scratch() as root:
            for program in ("deep", "flux", "prism"):
                out = root / (program + ".com")
                subprocess.run(["nasm", "-f", "bin", "worlds/dos/" + program + ".asm",
                                "-o", out], check=True, cwd=ROOT)
                self.assertTrue(0 < out.stat().st_size < 65281)
