"""Observer independence, fixed message profile and evidence replay."""

import asyncio
import contextlib
import io
import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bench.input_lab import build as lab
from bench.input_lab import monitor as output
from bench.input_lab.replay import parse, replay
from bench.input_lab.wire import CHUNK, Frame, Trial, checksum
from bench.input_radio import build, monitor, protocol, provision, run
from bench.portable_boot.guest import WRITES
from harness import x86_ble as ble
from tests.git_history import require_revision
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
        self.connections = 1
        self.starts = []

    async def reconnect(self):
        self.connections += 1
        self.nonce = bytes([self.connections]) * 16
        self.key = ble.tag(self.root, b"POS1\1" + self.nonce)
        self.challenge = ble.CHALLENGE + self.nonce

    async def transfer(self, p):
        if p == ble.CHALLENGE:
            return self.challenge + ble.tag(self.root, self.challenge)[:4]
        seq, op, offset = struct.unpack_from("<IBH", p)
        if len(self.starts) < self.connections:
            self.starts.append(seq)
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


class Interrupted(Loopback):
    def __init__(self, *interrupt):
        super().__init__()
        self.interrupt = set(interrupt)
        self.calls = 0

    async def transfer(self, p):
        reply = await super().transfer(p)
        self.calls += 1
        if self.calls in self.interrupt:
            raise ConnectionError("lost response")
        return reply


class Protocol(unittest.TestCase):
    def test_reconnect_waits_for_the_same_advertising_observer(self):
        radio = monitor.Radio("first")
        scanner = SimpleNamespace(find_device_by_filter=AsyncMock(return_value=None))
        with patch.object(ble.Bluetooth, "_connect", new_callable=AsyncMock) as connect:
            asyncio.run(radio._connect(None, scanner))
            scanner.find_device_by_filter.assert_not_awaited()
            with self.assertRaisesRegex(ConnectionError, "advertising"):
                asyncio.run(radio._connect(None, scanner))
            connect.assert_awaited_once()
            accept = scanner.find_device_by_filter.await_args.args[0]
            peer = SimpleNamespace(address="first")
            service = SimpleNamespace(service_uuids=[ble.SERVICE])
            self.assertFalse(accept(SimpleNamespace(address="other"), service))
            self.assertFalse(accept(peer, SimpleNamespace(service_uuids=[])))
            self.assertTrue(accept(peer, service))
            scanner.find_device_by_filter.return_value = peer
            asyncio.run(radio._connect(None, scanner))
            self.assertEqual(connect.await_count, 2)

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

    def test_reconnect_resumes_missing_page_under_new_challenge(self):
        link = Interrupted(3)
        reader = output.Reader()
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            asyncio.run(monitor.follow(link, link.root, reader, reconnects=1))
        self.assertEqual(link.starts, [0, 0])
        self.assertEqual(link.offsets[:4], [0, CHUNK, CHUNK, 2 * CHUNK])
        self.assertEqual(reader.result["replay"], "matched")
        self.assertFalse(link.choices)

    def test_lost_control_reply_only_prompts_a_new_observation(self):
        link = Interrupted(3)
        link.pages = list(output.recorded(PREVIOUS / "bound.frames"))
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()) as log,
            self.assertRaisesRegex(ValueError, "unconfirmed"),
        ):
            asyncio.run(
                monitor.follow(
                    link, link.root, output.Reader(), action="3", reconnects=2
                )
            )
        self.assertIn("No automatic repeat", log.getvalue())
        self.assertEqual(link.offsets, [0, 0])
        self.assertEqual(len(link.choices), 1)
        self.assertEqual(link.starts, [0, 0])

    def test_reconnect_limit_and_protocol_errors(self):
        with contextlib.redirect_stderr(io.StringIO()):
            lost = Interrupted(1, 2, 3)
            with self.assertRaisesRegex(ConnectionError, "lost response"):
                asyncio.run(
                    monitor.follow(lost, lost.root, output.Reader(), reconnects=2)
                )
            self.assertEqual(lost.connections, 3)
            bad = Loopback()
            bad.mode = "tag"
            with self.assertRaisesRegex(ValueError, "Bad response tag"):
                asyncio.run(
                    monitor.follow(bad, bad.root, output.Reader(), reconnects=2)
                )
            self.assertEqual(bad.connections, 1)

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
FIRST = "59882da029cddf0f4a8adab0570380a2d0a665ee"
SECOND = "8e5a0a30de8ce4c06643a14ca50c2f97162cb79b"


def observation(folder, accel, name):
    path = folder / accel / (name + ".frames")
    trial = Trial()
    for frame in output.recorded(path):
        trial.accept(Frame.read(frame))
    return trial


class PanelEvidence(unittest.TestCase):
    folder = ROOT / "bench/results/input-lab/v0.13.15"

    def test_same_module_and_refusal_of_mixed_pairs(self):
        def read(name):
            return json.loads((self.folder / (name + ".json")).read_text())

        control, radio, cycle, mixed = map(read, ("control", "radio", "cycle", "mixed"))
        current = control["manifest"]
        self.assertEqual(current["version"], "v0.13.15-lab")
        self.assertEqual(mixed["manifest"], current)
        old = RESULTS / "v0.13.14/portable.json"
        self.assertEqual(mixed["previous"], json.loads(old.read_text())["manifest"])
        for group in (radio, cycle):
            common = group["manifest"]["control"]
            self.assertEqual(common, {k: current[k] for k in common})
        for accel in ("kvm", "tcg"):
            rows = mixed["runs"][accel]
            self.assertEqual([r["case"] for r in rows], ["old-module", "old-workspace"])
            for row in rows:
                self.assertEqual(row["result"]["driver"], "File check failed")
                self.assertEqual(row["result"]["edit"], "ok")
            for row in [*rows, *control["runs"][accel], *radio["runs"][accel].values()]:
                self.assertTrue(row["unchanged"])
        for row in cycle["runs"]:
            self.assertTrue(row["trial_consumed"] and row["returned_without_reset"])
            self.assertTrue(row["internal_identical"])

    def test_panel_and_peers_replay_the_same_reports_and_decisions(self):
        for accel in ("kvm", "tcg"):
            pairs = [("radio", "display")]
            if accel == "kvm":
                pairs.append(("peer", "peer-qr"))
            control = replay(observation(self.folder, accel, "control"), reports=True)
            self.assertEqual(
                (len(control["reports"]), len(control["decisions"])), (30, 7)
            )
            for peer, panel in pairs:
                wire = observation(self.folder, accel, peer)
                grid = observation(self.folder, accel, panel)
                self.assertEqual(len(wire.contents()), 670)
                self.assertEqual(wire.contents(), grid.contents())
                self.assertEqual(
                    run.same_learning(replay(grid, reports=True)),
                    run.same_learning(control),
                )
            plug = replay(observation(self.folder, accel, "plug"), reports=True)
            self.assertEqual(run.same_learning(plug), run.same_learning(control))


class Evidence(unittest.TestCase):
    folder = RESULTS / "v0.13.11"
    version = "v0.13.11-lab"
    revision = "638692d3970009fa0367806980fca80484c6ace8"

    def source(self, path):
        if not self.revision:
            return (ROOT / path).read_bytes()
        return subprocess.check_output(
            ["git", "cat-file", "blob", self.revision + ":" + path], cwd=ROOT
        )

    def test_build_and_readback_inventory(self):
        recorded = json.loads((self.folder / "rehearsal.json").read_text())
        copied = json.loads((self.folder / "readback.json").read_text())
        self.assertEqual(recorded["source"], "build")
        self.assertEqual(copied["source"], "readback")
        manifest = recorded["manifest"]
        self.assertEqual(manifest, copied["manifest"])
        if self.revision:
            require_revision(self, self.revision)
        self.assertEqual(manifest["control"]["version"], self.version)
        for name, paths in (
            ("observer", lab.SHARED + build.RADIO),
            ("control", lab.INPUTS),
        ):
            if self.revision in (FIRST, SECOND):
                if name == "observer":
                    paths = (*paths, "gate/x86/draw.h")
                else:
                    paths = tuple(p for p in paths if p != "bench/input_lab/handoff.c")
            if self.revision:
                paths = tuple(
                    p for p in paths if Path(p).name not in ("access.h", "attach.c")
                )
            expected = {p: lab.digest(self.source(p)) for p in paths}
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
            if self.revision == FIRST:
                self.assertTrue(again["auto"])
            else:
                for mode, r in (
                    ("b", cases["cold"]),
                    ("a", cases["ready"]),
                    ("b", again),
                ):
                    self.assertTrue(r["trace_before_start"])
                    self.assertEqual(r["activation"], mode)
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
            runs = json.loads((self.folder / "rehearsal.json").read_text())["runs"][
                accel
            ]
            again = json.loads((self.folder / "readback.json").read_text())["runs"][
                accel
            ]["cold"]
            base = replay(observation(self.folder, accel, "control"), reports=True)
            self.assertEqual(base["selected_by"], "keyboard")
            self.assertEqual(base["timing"], runs["control"]["timing"])
            self.assertEqual(base["samples"], 30)
            self.assertEqual(len(base["decisions"]), 7)
            display = observation(self.folder, accel, "display")
            self.assertEqual(
                display.contents(), observation(self.folder, accel, "radio").contents()
            )
            for source, row in (("radio", runs["cold"]), ("readback", again)):
                trial = observation(self.folder, accel, source)
                result = replay(trial, reports=True)
                self.assertEqual(result["selected_by"], "Bluetooth")
                self.assertEqual(
                    [v["cause"] for v in result["decisions"]],
                    ["Bluetooth"] * 6 + ["report"],
                )
                self.assertEqual(result["timing"], row["timing"])
                self.assertEqual(run.same_learning(base), run.same_learning(result))
            rapid = replay(observation(self.folder, accel, "burst"), reports=True)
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
        trace = observation(self.folder, "kvm", "radio").contents()
        self.assertEqual(trace[-37], 0xF0)
        for data in (
            trace[:-1],
            trace + b"\0",
            trace[:-36] + bytes(36),
            b"\xc2" + trace[1:],
        ):
            with self.assertRaises(ValueError):
                parse(data, 8)


class FirstEvidence(Evidence):
    folder = RESULTS
    version = "v0.13.9-lab"
    revision = FIRST


class SecondEvidence(Evidence):
    folder = RESULTS / "v0.13.10"
    version = "v0.13.10-lab"
    revision = SECOND


class HandoffEvidence(unittest.TestCase):
    folder = RESULTS / "v0.13.11"

    def read(self, name):
        return json.loads((self.folder / (name + ".json")).read_text())

    def check_drives(self, row):
        self.assertTrue(row["unchanged"])
        self.assertEqual(row["initial"], row["drives"])
        for name in ("stick", "internal"):
            self.assertTrue(all(row["drives"][name][k] == 0 for k in WRITES))

    def test_same_build_and_portable_controls(self):
        manifest = self.read("rehearsal")["manifest"]
        clean = self.read("portable")
        self.assertEqual(self.read("handoff")["manifest"], manifest)
        for key, value in manifest["control"].items():
            self.assertEqual(clean["manifest"][key], value)
        self.assertNotIn(
            "bench/input_lab/fixture_mouse.c", manifest["control"]["inputs"]
        )
        self.assertEqual(set(clean["runs"]), {"kvm", "tcg"})
        for rows in clean["runs"].values():
            self.assertEqual(len(rows), 6)
            for row in rows:
                self.check_drives(row)
            cases = {row["case"]: row["result"] for row in rows}
            self.assertEqual(cases["usb"]["selected"], "PROCESSOR")
            self.assertEqual(cases["synthetic-pad"]["owned_usb"], "open_denied")
            self.assertEqual(cases["synthetic-pad"]["trace"]["replay"], "matched")
            self.assertEqual(cases["controls"]["two_mice"], "rejected")
            self.assertEqual(cases["absent"]["driver"], "Not installed")
            self.assertEqual(cases["damaged"]["driver"], "File check failed")
            self.assertEqual(cases["monitor"]["matched_bytes"], 670)

    @unittest.skipUnless(shutil.which("cc"), "Native replay")
    def test_local_handoff_and_verified_return(self):
        runs = self.read("handoff")["runs"]
        self.assertEqual(set(runs), {"kvm", "tcg"})
        for accel, rows in runs.items():
            self.assertEqual(set(rows), {"control", "monitor", "refused"})
            for row in rows.values():
                self.check_drives(row)
            self.assertEqual(rows["refused"]["driver_return"], "unconfirmed")
            self.assertNotIn("restored_reports", rows["refused"])
            self.assertEqual(rows["control"]["selected"], "PROCESSOR")
            observer = rows["monitor"]
            self.assertEqual(observer["ignored_remote_keys"], 4)
            self.assertTrue(observer["observed_after_return"])
            callback = observation(self.folder, accel, "callback")
            self.assertEqual(len(callback.contents()), observer["matching_bytes"])
            self.assertEqual(
                callback.contents(),
                observation(self.folder, accel, "callback-radio").contents(),
            )
            baseline = replay(observation(self.folder, accel, "control"), reports=True)
            for name, case, operation in (
                ("poll", "control", "MOUSE POLLING"),
                ("callback", "monitor", "MOUSE CALLBACK"),
            ):
                row = rows[case]
                result = replay(observation(self.folder, accel, name), reports=True)
                self.assertEqual(result["selected_by"], "keyboard")
                self.assertEqual(result["reply"], row["access"])
                self.assertEqual(result["reply"]["operation"], operation)
                self.assertEqual(result["reply"]["owner"], "BOUND")
                self.assertEqual(result["timing"], row["timing"])
                self.assertEqual(result["verdict"], "passed")
                self.assertEqual(row["restored_reports"], 5)
                self.assertEqual(run.same_learning(result), run.same_learning(baseline))


class PhysicalSummary(unittest.TestCase):
    def test_handoff_was_not_offered(self):
        record = json.loads((RESULTS / "v0.13.11/physical.json").read_text())
        (trial,) = record["trials"]
        self.assertIn("could not confirm", record["display"])
        self.assertEqual(trial["selected_by"], "keyboard")
        self.assertEqual(trial["found"]["USB mouse"], 1)
        self.assertEqual(trial["reply"]["owner"], "BOUND")
        self.assertEqual(trial["reply"]["operation"], "OPEN BY DRIVER")
        self.assertEqual(trial["reply"]["efi"], "800000000000000F")
        self.assertEqual(trial["replay"], "no assignment attempted")
        self.assertNotIn("samples", trial)

    def test_no_reports_reached_the_learner(self):
        record = json.loads((RESULTS / "v0.13.10/physical.json").read_text())
        pad, attached, absolute, unplugged, usb, mouse, local = record["trials"]
        self.assertEqual(pad["access"], "unavailable")
        self.assertEqual(usb["reply"]["owner"], "BOUND")
        self.assertEqual(usb["reply"]["efi"], "800000000000000F")
        for item in (pad, usb):
            self.assertNotIn("samples", item)
            self.assertEqual(item["replay"], "no assignment attempted")
        self.assertEqual(
            [x["found"]["relative"] for x in (attached, unplugged, mouse)], [3, 2, 3]
        )
        waiting = 0
        for trial in (attached, absolute, unplugged, mouse, local):
            self.assertEqual(trial["replay"], "matched")
            self.assertEqual(trial["reason"], "silent")
            self.assertEqual(trial["samples"], 0)
            first, last = trial["cues"]
            self.assertEqual(first["cause"], trial["selected_by"])
            self.assertEqual(last["cause"], "keyboard")
            self.assertEqual(last["errors"] + last["still"], 0)
            self.assertEqual(last["idle"] * trial["reply"]["detail"], last["waiting"])
            waiting += last["waiting"]
        self.assertEqual(local["selected_by"], "keyboard")
        self.assertEqual(waiting, 50875)
