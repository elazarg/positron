"""Observer independence, fixed message profile and evidence replay."""

import asyncio
import contextlib
import io
import json
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

from bench.input_lab import build as lab
from bench.input_lab import monitor as output
from bench.input_lab.replay import parse, replay
from bench.input_lab.wire import CHUNK, Frame, Trial, checksum
from bench.input_radio import build, monitor, protocol, provision, run
from bench.portable_boot.guest import WRITES
from harness import x86_ble as ble
from tools import build_x86, kloc, portable, x86_ble_kit, x86_media

ROOT = build_x86.ROOT
PREVIOUS = ROOT / "bench/results/input-lab/v0.13.8"


class Build(unittest.TestCase):
    @unittest.skipUnless(
        shutil.which(build_x86.compiler()) and shutil.which(build_x86.linker()[0]),
        "EFI toolchain",
    )
    def test_no_radio_in_control_and_exact_control_in_observer(self):
        clean, record = lab.assemble(lab.snapshot())
        wrapped, manifest = build.bundle()
        self.assertFalse(set(build.RADIO) & set(lab.INPUTS))
        self.assertEqual(record, manifest["control"])
        self.assertFalse(manifest["observer"]["firmware"])
        self.assertLessEqual(manifest["observer"]["lines"], kloc.BUDGETS["stage1"])
        self.assertEqual(wrapped[portable.MOUSE], clean[portable.MOUSE])
        self.assertEqual(wrapped[build.BOOT].count(clean[build.BOOT]), 1)
        self.assertTrue(
            all(
                n not in build.RADIO
                for n in (
                    "gate/x86/ble/usb.c",
                    "gate/x86/ble/machine.c",
                    "gate/x86/ble/console.c",
                )
            )
        )
        for key in (b"", bytes(17)):
            with self.assertRaises(ValueError):
                build.guest_image(wrapped, key)
        image = build.guest_image(wrapped, bytes(range(16)))
        with self.assertRaises(ValueError):
            x86_media.verify(
                image, drivers=[(portable.MOUSE_FILE, wrapped[portable.MOUSE])]
            )
        with self.assertRaises(ValueError):
            build.guest_image({**wrapped, "EFI/BOOT/TRACE.KEY": bytes(range(16))}, None)

    def test_controller_key_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "observer.key"
            secret = provision.controller_key(path, create=True)
            self.assertEqual(len(secret), 16)
            self.assertEqual(provision.controller_key(path, create=True), secret)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                provision.controller_key(path)
            path.chmod(0o600)
            path.write_bytes(b"")
            with self.assertRaises(ValueError):
                provision.controller_key(path)
        with self.assertRaises(ValueError):
            provision.controller_key(ROOT / "TRACE.KEY")


class Loopback:
    """Answer a frame request with a recorded guest frame, never a live key."""

    def __init__(self):
        self.nonce = bytes(range(16))
        self.root = bytes(range(16, 32))
        self.key = ble.tag(self.root, b"POS1\1" + self.nonce)
        self.challenge = ble.CHALLENGE + self.nonce
        self.mode = None
        self.pages = list(output.recorded(PREVIOUS / "usb.frames"))
        self.offsets = []
        self.choices = []

    async def transfer(self, p):
        if p == ble.CHALLENGE:
            return self.challenge + ble.tag(self.root, self.challenge)[:4]
        seq, op, offset = struct.unpack_from("<IBH", p)
        if p[-16:] != ble.tag(self.key, b"Q" + p[:-16]) or offset:
            raise AssertionError("Malformed request")
        if op == protocol.READ_FRAME:
            _, pos = struct.unpack("<II", p[7:-16])
            self.offsets.append(pos)
        else:
            self.choices.append(p[7:-16])
            pos = 0
        frame = self.pages[pos // CHUNK]
        body = struct.pack("<IB", seq + (2 if self.mode == "seq" else 1), 0) + frame
        if self.mode == "frame":
            body = body[:-1] + bytes([body[-1] ^ 1])
        reply = body + ble.tag(self.key, b"R" + body)
        if self.mode == "short":
            return reply[:5]
        if self.mode == "tag":
            return reply[:-1] + bytes([reply[-1] ^ 1])
        return reply


class Protocol(unittest.TestCase):
    def test_all_pages_and_controller_snapshot(self):
        link = Loopback()
        reader = output.Reader()
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            asyncio.run(monitor.follow(link, link.root, reader))
        self.assertEqual(link.offsets, [i * CHUNK for i in range(len(link.pages))])
        self.assertEqual(reader.result["replay"], "matched")
        self.assertEqual(reader.result["samples"], 30)
        self.assertFalse(link.choices)

    def test_bad_reply_and_wrong_observer_do_not_advance(self):
        async def run():
            link = Loopback()
            with self.assertRaisesRegex(ValueError, "Wrong observer"):
                await protocol.Monitor.open(link, bytes(16))
            m = await protocol.Monitor.open(link, link.root)
            for mode in ("tag", "short", "seq", "frame"):
                link.mode = mode
                with self.assertRaises(ValueError):
                    await m.read()
                self.assertEqual(m.seq, 0)
            link.mode = None
            first = Frame.read(await m.read())
            self.assertEqual(m.seq, 1)
            with self.assertRaises(ValueError):
                await m.command(first, "next")
            await m.command(first, "reset")
            self.assertEqual(link.choices, [first.command("reset")])

        asyncio.run(run())

    def test_pre_action_frame_is_not_proof(self):
        link = Loopback()
        link.pages = list(output.recorded(PREVIOUS / "bound.frames"))
        reader = output.Reader()
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaisesRegex(ValueError, "unconfirmed"),
        ):
            asyncio.run(monitor.follow(link, link.root, reader, action="3"))
        self.assertEqual(len(link.choices), 1)

    def test_missing_partial_page_is_re_read(self):
        link = Loopback()
        page = bytearray(link.pages[0][:-4])
        struct.pack_into("<I", page, 10, 40)
        page[19] = 0
        page[62:] = bytes(40)
        trial = Trial()
        trial.accept(Frame.read(page + checksum(page)))
        trial.accept(Frame.read(link.pages[1]))
        m = protocol.Monitor(link, link.key)
        asyncio.run(m.read(trial))
        self.assertEqual(link.offsets, [0])


RESULTS = ROOT / "bench/results/input-radio"


def observation(accel, name):
    path = RESULTS / accel / (name + ".frames")
    trial = Trial()
    for frame in output.recorded(path):
        trial.accept(Frame.read(frame))
    return trial


class Evidence(unittest.TestCase):
    def test_build_and_readback_inventory(self):
        recorded = json.loads((RESULTS / "rehearsal.json").read_text())
        copied = json.loads((RESULTS / "readback.json").read_text())
        self.assertEqual(recorded["source"], "build")
        self.assertEqual(copied["source"], "readback")
        manifest = recorded["manifest"]
        self.assertEqual(manifest, copied["manifest"])
        self.assertEqual(manifest["control"]["version"], lab.VERSION)
        for name, paths in (
            ("observer", lab.SHARED + build.RADIO),
            ("control", lab.INPUTS),
        ):
            expected = {p: lab.digest((ROOT / p).read_bytes()) for p in paths}
            self.assertEqual(manifest[name]["inputs"], expected)
        self.assertEqual(
            manifest["observer"]["firmware"],
            {k: digest for k, (_, digest) in x86_ble_kit.FILES.items()},
        )
        self.assertEqual(copied["without_firmware"], recorded["without_firmware"])
        self.assertEqual(recorded["without_firmware"]["firmware"], {})
        self.assertEqual(set(recorded["runs"]), {"tcg", "kvm"})
        self.assertEqual(set(copied["runs"]), {"tcg", "kvm"})
        for accel, cases in recorded["runs"].items():
            self.assertEqual(
                set(cases),
                {
                    "control",
                    "ready",
                    "cold",
                    "split",
                    "other",
                    "removed",
                    "no-key",
                    "no-random",
                    "no-firmware",
                },
            )
            again = copied["runs"][accel]["cold"]
            for r in [*cases.values(), again]:
                self.assertTrue(r["unchanged"])
                self.assertEqual(r["initial"]["internal"], r["drives"]["internal"])
                self.assertEqual(r["drives"]["internal"]["rd_bytes"], 4096)
                for drive in ("internal", "stick"):
                    self.assertTrue(all(r["drives"][drive][k] == 0 for k in WRITES))
            self.assertEqual(cases["split"]["fragments"], 3333)
            for c in (
                "split",
                "other",
                "removed",
                "no-key",
                "no-random",
                "no-firmware",
            ):
                self.assertEqual(cases[c]["local_reports"], 5)
            self.assertEqual(cases["cold"]["fragments"], 2729)
            self.assertEqual(cases["ready"]["fragments"], 0)
            self.assertTrue(cases["removed"]["removed"])
            for r in (cases["cold"], cases["ready"], again):
                self.assertEqual(
                    (r["connections"], r["rejected_requests"], r["ignored_controls"]),
                    (2, 5, 3),
                )
                self.assertEqual(r["matching_bytes"], 670)
                self.assertTrue(r["local_stop"] and r["remote_reset"])
                self.assertEqual(r["radio_resets_during_trial"], 0)
            for r in (cases["cold"], cases["ready"]):
                self.assertEqual(
                    (r["matched_reports"], r["matched_decisions"]), (30, 7)
                )

    @unittest.skipUnless(shutil.which("cc"), "Native replay")
    def test_guest_replay_and_identical_learning(self):
        for accel in ("kvm", "tcg"):
            runs = json.loads((RESULTS / "rehearsal.json").read_text())["runs"][accel]
            again = json.loads((RESULTS / "readback.json").read_text())["runs"][accel][
                "cold"
            ]
            base = replay(observation(accel, "control"), reports=True)
            self.assertEqual(base["selected_by"], "keyboard")
            self.assertEqual(base["timing"], runs["control"]["timing"])
            self.assertEqual(base["samples"], 30)
            self.assertEqual(len(base["decisions"]), 7)
            display = observation(accel, "display")
            self.assertEqual(display.contents(), observation(accel, "radio").contents())
            for source, row in (("radio", runs["cold"]), ("readback", again)):
                trial = observation(accel, source)
                result = replay(trial, reports=True)
                self.assertEqual(result["selected_by"], "Bluetooth")
                self.assertEqual(
                    [v["cause"] for v in result["decisions"]],
                    ["Bluetooth"] * 6 + ["report"],
                )
                self.assertEqual(result["timing"], row["timing"])
                self.assertEqual(run.same_learning(base), run.same_learning(result))
            rapid = replay(observation(accel, "burst"), reports=True)
            self.assertEqual(rapid["timing"], runs["control"]["burst"]["timing"])
            self.assertEqual(rapid["fields"], base["fields"])
            self.assertEqual(rapid["verdict"], "passed")
            for axis, stroke in enumerate(runs["control"]["burst"]["strokes"]):
                reports = [
                    bytes.fromhex(p["bytes"])
                    for p in rapid["reports"]
                    if p["cue"] == stroke["cue"]
                ]
                self.assertEqual(stroke["device_reports"], len(reports))
                self.assertEqual(stroke["distance"], stroke["host_steps"])
                self.assertEqual(sum(p[axis + 1] for p in reports), stroke["distance"])

    def test_corrupted_timing_and_origin_are_rejected(self):
        trace = observation("kvm", "radio").contents()
        self.assertEqual(trace[-37], 0xF0)
        for data in (
            trace[:-1],
            trace + b"\0",
            trace[:-36] + bytes(36),
            b"\xc2" + trace[1:],
        ):
            with self.assertRaises(ValueError):
                parse(data, 8)
